"""원격 DB 스키마가 코드와 맞는지 읽기 전용으로 확인한다.

    python -m agents.schema_check            # .env의 DB(보통 원격 Supabase)
    python -m agents.schema_check --json     # 결과를 JSON으로

PG 통합 테스트는 로컬 PG에서만 돈다(tests/conftest.py). 그래서 로컬에서 통과한 코드가 원격에서
깨지는 경우, 곧 구조 차이만 여기서 따로 본다.
  ① 마이그레이션: 저장소의 migrations/*.sql 과 원격 lab_migrations
  ② 뷰 컬럼: 평가 샘플의 lab.v_* 컬럼(eval/sample.COLUMNS, 에이전트와 정답 SQL이 기대하는 구조)과 원격
  ③ 코드가 기대하는 값: 상태·채널·결제수단 등 범주 값(SELECT DISTINCT, 최대 50개)

쓰기는 하지 않는다. 세션을 READ ONLY로 바꾼 뒤 transaction_read_only가 on인지 확인하고 시작하며,
확인되지 않으면 아무것도 조회하지 않고 끝낸다. 행 값은 읽지 않고 구조와 범주 값만 읽는다
(고객 식별 컬럼은 범주 검사 대상에 넣지 않는다).
"""
import argparse
import json
import sys

import psycopg

from .db import MIGRATIONS, conninfo_from_env
from .eval.sample import COLUMNS

# 코드(채점·의도 검사·지시문)가 문자열로 기대하는 범주 값. required는 없으면 오류, 나머지는 주의.
# sample은 평가 샘플(agents/eval/sample.py)의 값이고 원격 시드(server/fixtures/db.mjs)와 같은 이름을 쓴다.
# remote_only는 일부러 샘플에 넣지 않은 원격 값이다(경고 대신 info에 적는다). 골든 설계 §3.1 참고.
EXPECTED_VALUES = {
    ("v_orders", "status"): {"required": {"completed"}, "sample": {"completed", "cancelled"}},
    ("v_orders", "channel"): {"required": set(), "sample": {"모바일 앱", "오프라인"}},
    ("v_payments", "method"): {"required": set(), "sample": {"신용카드", "간편결제", "현대백화점 상품권"}},
    ("v_customers", "grade"): {"required": set(), "sample": {"일반", "실버", "골드", "VIP"}},
    ("v_products", "category"): {"required": set(), "sample": {"패션", "식품", "리빙"},
                                 "remote_only": {"뷰티"}},
    ("v_budget_daily", "department"): {"required": set(), "sample": {"CRM 캠페인", "디지털 마케팅", "점포 프로모션"}},
}
# 날짜를 text로 둔 샘플과 date·timestamp인 원격은 SQL 비교(>= '2025-03-01')가 같게 동작한다.
COMPATIBLE_TYPES = {
    "text": {"text", "character varying", "date", "timestamp without time zone", "timestamp with time zone"},
    "bigint": {"bigint", "integer", "smallint", "numeric"},
}


def _read_only(conn):
    conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    conn.commit()
    state = conn.execute("SHOW transaction_read_only").fetchone()[0]
    conn.rollback()
    if state != "on":
        raise RuntimeError(f"읽기 전용 세션을 확인하지 못했다(transaction_read_only={state}). 조회하지 않는다")


def check(conn):
    """원격 스키마 점검 결과. errors가 비어 있으면 코드와 맞다."""
    q = lambda sql, params=None: conn.execute(sql, params).fetchall()
    errors, warnings, info = [], [], {}

    files = sorted(f.name for f in MIGRATIONS.glob("*.sql"))
    applied = {r[0] for r in q("SELECT name FROM lab_migrations")} if q(
        "SELECT to_regclass('public.lab_migrations')")[0][0] else set()
    pending = [f for f in files if f not in applied]
    unknown = sorted(applied - set(files))
    info["migrations"] = {"applied": len(applied), "files": len(files)}
    if pending:
        warnings.append(f"원격에 아직 적용되지 않은 마이그레이션: {', '.join(pending)} (서비스 시작 때 적용된다)")
    if unknown:
        errors.append(f"저장소에 없는 마이그레이션이 원격에 적용돼 있다: {', '.join(unknown)}")

    for view, expected in COLUMNS.items():
        remote = q("SELECT column_name, data_type FROM information_schema.columns"
                   " WHERE table_schema='lab' AND table_name=%s ORDER BY ordinal_position", (view,))
        if not remote:
            errors.append(f"lab.{view} 뷰가 원격에 없다")
            continue
        types = dict(remote)
        missing = [c for c, _ in expected if c not in types]
        extra = [c for c in types if c not in dict(expected)]
        if missing:
            errors.append(f"lab.{view}: 코드가 쓰는 컬럼이 원격에 없다: {', '.join(missing)}")
        if extra:
            warnings.append(f"lab.{view}: 샘플에 없는 원격 컬럼(에이전트는 볼 수 있지만 평가하지 않는다): {', '.join(extra)}")
        for col, kind in expected:
            if col in types and types[col] not in COMPATIBLE_TYPES.get(kind, {kind}):
                errors.append(f"lab.{view}.{col}: 타입이 다르다(샘플 {kind}, 원격 {types[col]})")

    for (view, col), want in EXPECTED_VALUES.items():
        if col not in {c for c, in q("SELECT column_name FROM information_schema.columns"
                                     " WHERE table_schema='lab' AND table_name=%s", (view,))}:
            continue  # 위에서 컬럼 누락으로 이미 보고했다
        values = {r[0] for r in q(f'SELECT DISTINCT "{col}" FROM lab."{view}" WHERE "{col}" IS NOT NULL LIMIT 50')}
        info[f"{view}.{col}"] = sorted(map(str, values))
        if want["required"] - values:
            errors.append(f"lab.{view}.{col}: 코드가 기대하는 값이 원격에 없다: {', '.join(sorted(want['required'] - values))}")
        if want["sample"] - values:
            warnings.append(f"lab.{view}.{col}: 평가 샘플의 값 중 원격에 없는 것: {', '.join(sorted(want['sample'] - values))}")
        known = values & want.get("remote_only", set())
        if known:
            info[f"{view}.{col}.remote_only"] = sorted(map(str, known))
        if values - want["sample"] - known:
            warnings.append(f"lab.{view}.{col}: 평가 샘플에 없는 원격 값: "
                            f"{', '.join(sorted(map(str, values - want['sample'] - known)))}")
    conn.rollback()
    return {"ok": not errors, "errors": errors, "warnings": warnings, "info": info}


def main(argv=None):
    from .config import SETTINGS  # noqa: F401  (.env 로드)
    parser = argparse.ArgumentParser(description="원격 DB 스키마가 코드와 맞는지 읽기 전용으로 확인한다")
    parser.add_argument("--json", action="store_true", help="결과를 JSON으로 출력한다")
    args = parser.parse_args(argv)
    conninfo = conninfo_from_env()
    host = psycopg.conninfo.conninfo_to_dict(conninfo).get("host")
    with psycopg.connect(conninfo, autocommit=False) as conn:
        _read_only(conn)
        report = {"host": host, **check(conn)}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"대상: {host} (읽기 전용)")
        print(f"마이그레이션: 원격 {report['info']['migrations']['applied']} / 저장소 {report['info']['migrations']['files']}")
        for e in report["errors"]:
            print("오류:", e)
        for w in report["warnings"]:
            print("주의:", w)
        print("결과:", "코드와 맞다" if report["ok"] else "코드와 맞지 않는다")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
