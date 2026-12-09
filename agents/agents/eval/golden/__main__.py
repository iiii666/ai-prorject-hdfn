"""CLI: uv run python -m agents.eval.golden check|stats|build|review|decide|freeze

check   합성 샘플에서 정답 SQL을 실행해 검사한다(PostgreSQL 필요, LLM 비용 없음). 오류가 있으면 종료 코드 1.
stats   뷰·조인·도메인 커버리지를 쿼터와 비교한다(DB 불필요).
build   쿼터 칸별 후보를 생성하고 검수1~3을 돌려 후보 파일을 쓴다. --confirm이 없으면 예상 비용만 보여 준다.
review  후보 파일의 상태와 사유를 보여 준다.
decide  후보를 승인(approve)·탈락(reject)한다: decide FILE approve ID [ID ...]
freeze  승인된 후보와 사람이 쓴 문항(manual_v2.jsonl)으로 tasksets/sql_v2.jsonl을 쓴다.
recheck 샘플이 바뀐 뒤 후보의 검수1을 다시 돌려 정답 결과를 갱신한다.
build --more  승인이 모자란 칸만 다시 생성해 후보 파일에 덧붙인다.
"""
import argparse
import json
import sys
from pathlib import Path
from collections import Counter

from ..runner import load_taskset
from .stats import coverage

CANDIDATES = Path(__file__).with_name("candidates")


def _print_check(report):
    print(f"{report['n']}문항 · 오류 {report['errors']} · 경고 {report['warnings']}")
    for i in report["issues"]:
        mark = "오류" if i["level"] == "error" else "경고"
        print(f"  [{mark}] {i['task_id']:9} {i['code']:24} {i['message']}")


def _print_stats(c):
    print(f"{c['n']}문항 · 유형 {c['by_type']} · split {c['by_split']}")
    print("뷰 커버리지")
    for r in c["views"]:
        print(f"  {'✓' if r['ok'] else '✗'} {r['view']:20} {r['n']:3} / {r['target']}")
    print("조인 조합")
    for r in c["joins"]:
        print(f"  {'✓' if r['ok'] else '✗'} {r['name']:14} {r['n']:3} / {r['target']}")
    if c["domains"]:
        print("리니지 도메인")
        for r in c["domains"]:
            print(f"  {'✓' if r['ok'] else '✗'} {r['domain']:10} {r['n']:3} / {r['target']}")
    else:
        print("리니지 도메인: lineage 필드가 있는 문항이 없다")
    print(f"미충족 {len(c['unmet'])}칸")


def _db():
    from ...db import Database
    return Database.from_env()


def _build(a):
    from ...config import SETTINGS
    from ...harness.budget import UsageBudget
    from ..sample import SampleDatabase
    from . import build as b
    existing = b.load_candidates(a.out) if a.more else []
    cells = b.shortfall(existing) if a.more else list(b.CELLS)
    cells = [c for c in cells if not a.cells or c.id in a.cells.split(",")]
    round_no = 1 + max((int(c.id.split("-")[0][1:] or 1) for c in existing), default=0)
    models = b.Models(writer=a.writer or SETTINGS.default_model, judge=a.judge or b.SELF_CONTAINED_MODEL,
                      lower=a.lower or SETTINGS.lower_model)
    db = _db()
    try:
        with db.evaluation_snapshot() as snapshot:
            sample = SampleDatabase(snapshot)
            schema = b.schema_context(sample)
            est = b.estimate(cells, len(schema), models, SETTINGS.prices)
            print(f"칸 {est['cells']} · 후보 {est['drafts']} · 호출 {est['calls']} · 예상 ${est['cost_usd']} "
                  f"{est['by_stage']} · 모델 {models}")
            if models.writer == SETTINGS.default_model:
                print("주의: 생성 모델이 평가 대상 기본 모델과 같다. 자기선호가 생길 수 있다(설계 §10)")
            if not a.confirm:
                print("실행하려면 --confirm을 붙인다")
                return 0
            if est["cost_usd"] > a.limit:
                print(f"예상 비용이 한도 ${a.limit}를 넘는다")
                return 1
            from openai import OpenAI
            budget = UsageBudget(a.limit, SETTINGS.prices)
            def show(c):
                print(f"  {c.id:22} {c.status:8} {c.task.get('question', '')[:50]}  {'; '.join(c.reasons)[:120]}")
            cands = b.build(cells, sample, OpenAI(max_retries=1), models, budget, on_candidate=show,
                            existing=existing, round_no=round_no)
    finally:
        db.close()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    b.save_candidates(a.out, existing + cands)
    n = Counter(c.status for c in cands)
    print(f"후보 {len(cands)} {dict(n)} · 실제 비용 ${budget.used:.4f} · 저장 {a.out}")
    return 0


def _recheck(a):
    from ..sample import SampleDatabase
    from . import build as b
    cands = b.load_candidates(a.file)
    db = _db()
    try:
        with db.evaluation_snapshot() as snapshot:
            notes = b.recheck(cands, SampleDatabase(snapshot))
    finally:
        db.close()
    b.save_candidates(a.file, cands)
    print("\n".join(notes) or "바뀐 후보 없음")
    return 0


def _review(a):
    from . import build as b
    cands = b.load_candidates(a.file)
    for c in cands:
        print(f"{c.id:22} {c.status:8} {c.decision or '-':8} {c.task.get('question', '')}")
        print(f"    SQL  {c.task.get('gold_sql')}")
        if c.preview:
            print(f"    결과 {c.preview['columns']} {c.preview['rows'][:3]} ({c.preview['row_count']}행)")
        for r in c.reasons:
            print(f"    사유 {r}")
    print(Counter((c.status, c.decision) for c in cands))
    return 0


def _freeze(a):
    from . import build as b
    from ..runner import TASKSETS, Task, _dump
    manual = []
    if a.manual:
        with open(a.manual, encoding="utf-8") as f:
            manual = [_dump(Task.model_validate_json(line)) for line in f if line.strip()]
    tasks, short = b.freeze(b.load_candidates(a.file), manual)
    if short and not a.allow_short:
        print(f"쿼터가 모자란 칸: {short}. 더 생성하거나 --allow-short를 붙인다")
        return 1
    out = TASKSETS / f"{a.name}.jsonl"
    out.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks), encoding="utf-8")
    print(f"{len(tasks)}문항 저장 {out} · split {dict(Counter(t.get('split') for t in tasks))}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agents.eval.golden", description="골든 데이터셋 검사·커버리지")
    ap.add_argument("command", choices=["check", "stats", "build", "review", "decide", "freeze", "recheck"])
    ap.add_argument("args", nargs="*", help="review·decide·freeze: 후보 파일, decide는 이어서 approve|reject와 후보 id")
    ap.add_argument("--taskset", default="sql_v1")
    ap.add_argument("--json", help="결과를 JSON 파일로 저장")
    ap.add_argument("--cells", help="build: 생성할 칸 id(쉼표로 구분). 없으면 전체")
    ap.add_argument("--confirm", action="store_true", help="build: 실제로 생성한다(비용 발생)")
    ap.add_argument("--more", action="store_true", help="build: --out 후보 파일에서 승인이 모자란 칸만 다시 생성해 덧붙인다")
    ap.add_argument("--limit", type=float, default=5.0, help="build: 비용 한도(달러)")
    ap.add_argument("--out", default=str(CANDIDATES / "candidates.jsonl"), help="build: 후보 파일 경로")
    ap.add_argument("--writer"), ap.add_argument("--judge"), ap.add_argument("--lower")
    ap.add_argument("--manual", help="freeze: 사람이 쓴 문항 파일")
    ap.add_argument("--name", default="sql_v2", help="freeze: 저장할 태스크셋 이름")
    ap.add_argument("--allow-short", action="store_true", help="freeze: 쿼터가 모자라도 저장한다")
    a = ap.parse_args(argv)
    if a.command == "build":
        return _build(a)
    if a.command in ("review", "decide", "freeze", "recheck"):
        if not a.args:
            ap.error(f"{a.command}: 후보 파일 경로가 필요하다")
        a.file = a.args[0]
        if a.command == "review":
            return _review(a)
        if a.command == "recheck":
            return _recheck(a)
        if a.command == "freeze":
            return _freeze(a)
        from . import build as b
        if len(a.args) < 3 or a.args[1] not in ("approve", "reject"):
            ap.error("decide FILE approve|reject ID [ID ...]")
        b.decide(a.file, a.args[2:], a.args[1])
        print(f"{a.args[1]}: {', '.join(a.args[2:])}")
        return 0
    tasks = load_taskset(a.taskset)
    if a.command == "stats":
        report = coverage(tasks)
        _print_stats(report)
        code = 0
    else:
        from ..sample import SampleDatabase
        from .checks import Checker
        db = _db()
        try:
            with db.evaluation_snapshot() as snapshot:
                report = Checker(SampleDatabase(snapshot)).check_all(tasks)
        finally:
            db.close()
        _print_check(report)
        code = 1 if report["errors"] else 0
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    return code


if __name__ == "__main__":
    sys.exit(main())
