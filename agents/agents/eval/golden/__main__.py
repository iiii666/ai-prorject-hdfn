"""CLI: uv run python -m agents.eval.golden check|stats [--taskset sql_v1] [--json out.json]

check  합성 샘플에서 정답 SQL을 실행해 검사한다(PostgreSQL 필요, LLM 비용 없음). 오류가 있으면 종료 코드 1.
stats  뷰·조인·도메인 커버리지를 쿼터와 비교한다(DB 불필요).
"""
import argparse
import json
import sys

from ..runner import load_taskset
from .stats import coverage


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


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agents.eval.golden", description="골든 데이터셋 검사·커버리지")
    ap.add_argument("command", choices=["check", "stats"])
    ap.add_argument("--taskset", default="sql_v1")
    ap.add_argument("--json", help="결과를 JSON 파일로 저장")
    a = ap.parse_args(argv)
    tasks = load_taskset(a.taskset)
    if a.command == "stats":
        report = coverage(tasks)
        _print_stats(report)
        code = 0
    else:
        from ...db import Database
        from ..sample import SampleDatabase
        from .checks import Checker
        db = Database.from_env()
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
