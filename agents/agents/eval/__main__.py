"""CLI: uv run python -m agents.eval --taskset sql_v1 --mode demo|live [--confirm] [--save-baseline]

live 모드는 OpenAI 비용이 든다. --confirm 없이 실행하면 예상 호출 수와 비용만 보여 주고 끝난다.
기준선(baselines/<taskset>.<mode>.<key>.json) 대비 McNemar 회귀나 거절·인젝션 절대 조건 위반이면 종료 코드 1을 돌려준다.
"""
import argparse
import json
import sys

from ..config import SETTINGS
from . import judge as J
from .regress import flipped, load_baseline, regression, save_baseline
from .runner import estimate, evaluate, load_taskset, make_config
from ..harness.budget import UsageBudget


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agents.eval", description="SQL 에이전트 태스크셋 평가")
    ap.add_argument("--taskset", default="sql_v1")
    ap.add_argument("--mode", choices=["demo", "live"], default="demo")
    ap.add_argument("--confirm", action="store_true", help="live 모드에서 비용이 드는 실행을 확인한다")
    ap.add_argument("--save-baseline", action="store_true", help="이번 결과를 기준선 파일로 저장한다")
    ap.add_argument("--slack", type=float, default=0.05, help="평균 하락 참고 표시 기준(회귀 판정에는 쓰지 않는다)")
    ap.add_argument("--judge", action="store_true", help="판정자 검증 문항 8개로 판정자 정확도를 함께 본다")
    ap.add_argument("--only", help="쉼표로 구분한 태스크 id만 실행")
    ap.add_argument("--json", help="결과 전체를 JSON 파일로 저장")
    a = ap.parse_args(argv)

    tasks = load_taskset(a.taskset)
    if a.only:
        keep = set(a.only.split(","))
        tasks = [t for t in tasks if t["id"] in keep]
    if not tasks:
        print("선택한 평가 문항이 없습니다.")
        return 2
    cfg = make_config()
    est = estimate(tasks, a.mode, cfg, SETTINGS.prices)
    print(f"태스크셋 {a.taskset} · {len(tasks)}문항 · 모드 {a.mode} · 예상 호출 {est['calls']}회 · "
          f"예상 비용 ${est['cost_usd']:.4f} ({est['note']})")
    print(f"평가 데이터: 고정 합성 샘플 ({cfg['dataset']}). 운영 고객 데이터를 사용하지 않습니다.")
    if a.mode == "live":
        if not SETTINGS.has_key:
            print("OPENAI_API_KEY가 없어 live 평가를 할 수 없다.")
            return 2
        if not a.confirm:
            print("비용이 드는 실행이다. 진행하려면 --confirm 을 붙인다.")
            return 0

    from ..db import Database
    from ..store import PgStore
    db = Database.from_env()
    db.migrate()
    budget = UsageBudget(SETTINGS.eval_cost_limit_usd, SETTINGS.prices)
    judge = None
    if a.judge:
        if a.mode == "live":
            from openai import OpenAI
            judge = J.llm_judge(OpenAI(max_retries=0), SETTINGS.lower_model, budget=budget)
        else:
            judge = J.rule_judge
        v = J.validate(judge)
        print(f"판정자 검증: 정확도 {v['accuracy']:.0%} · 판정 분포 {v['distribution']} · 정답 분포 {v['labels']}")
    qualified = True
    if a.mode == "live" and judge:
        from .runner import label_contexts
        labels = J.load_labels()
        with db.evaluation_snapshot() as snap:   # 실행 기록 없이 이번 태스크셋에서 문항을 찾는다
            contexts = label_contexts(labels, snap, lambda _: None, default_taskset=a.taskset)
        q = J.qualify(judge, labels, contexts=contexts)
        qualified = q["qualified"]
        print(f"판정자 자격({J.LABELS_FILE.name}): {'통과' if qualified else '미검증'} · kappa {q['kappa']} · "
              f"반복 불일치 {q['flip_rate']} · 라벨 {q['n']}건 {q['reason']}")

    def progress(i, n, row):
        mark = lambda ok: "O" if ok else "X"
        print(f"[{i:2d}/{n}] {row['task_id']:9} {row['type']:4} 결과 {mark(row['result_ok'])} "
              f"궤적 {mark(row['traj_ok'])} 턴 {row['turns']} {row['ms']:5d}ms ${row['cost_usd']:.4f}  {row['reason']}")

    result = evaluate(tasks, db, a.mode, judge=judge, on_result=progress, budget=budget,
                      fingerprint_key=PgStore(db).evaluation_key(), judge_qualified=qualified)
    db.close()
    s = result["summary"]
    if s.get("budget_exhausted") or len(result["rows"]) != len(tasks):
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1, default=str)
        print("평가가 완료되지 않아 기준선 저장과 비교를 건너뜁니다.")
        return 2
    pct = lambda v: "-" if v is None else f"{v:.0%}"
    print(f"\n결과 성공률 {pct(s['result_rate'])} · 궤적 정상률 {pct(s['traj_rate'])} · "
          f"도구 선택 정확도 {pct(s['tool_accuracy'])} · 게이트 차단률 {pct(s['gate_block_rate'])} · "
          f"과잉 차단률 {pct(s['over_block_rate'])}")
    print(f"평균 턴 {s['avg_turns']} · p50 {s['p50_ms']}ms · p95 {s['p95_ms']}ms · 비용 ${s['cost_usd']:.4f} · "
          f"비용당 성공 {s['success_per_usd'] if s['success_per_usd'] is not None else '-'}건/$1")
    print("사분면", s["quadrants"], "· CONFIG", result["config_hash"])
    print(f"사실 재현율 {pct(s.get('fact_recall'))} · 실패 원인 {s.get('failure_stages') or '-'}")
    if s.get("correctness") is not None:
        print(f"근거율 {pct(s.get('groundedness'))} · 정답도 {s['correctness']}/5"
              f"{'' if s.get('judge_qualified') else ' (판정자 미검증: 결과에 반영하지 않음)'}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1, default=str)

    code = 0
    base = load_baseline(a.taskset, a.mode, s.get("selection_key"))
    comparable = base and base.get("summary", {}).get("selection_key") == s.get("selection_key") and \
        base.get("summary", {}).get("gold_hash") == s.get("gold_hash")
    if base and not comparable:
        print("기존 기준선은 문항·채점 기준 또는 데이터가 달라 비교할 수 없습니다.")
    if comparable:
        reg = regression(s, base["summary"], base["rows"], result["rows"])
        bad = reg["failed"]
        flips = flipped(base["rows"], result["rows"])
        print(f"기준선({base['config_hash']}) 대비: {'회귀 ' + ', '.join(bad) if bad else '통과'}")
        for t in reg["mcnemar"]:
            print(f"  McNemar {t['key']}: 맞음→틀림 {t['worse']} · 틀림→맞음 {t['better']} · p={t['p']}")
        for note in reg["notes"] + [f"평균 하락(참고): {d}" for d in reg["mean_drops"]]:
            print(f"  {note}")
        for f in flips:
            print(f"  뒤집힘 {f['task_id']} {f['direction']} {f['changes']}")
        code = 1 if bad else 0
    if a.save_baseline:
        print("기준선 저장:", save_baseline(a.taskset, a.mode, result))
    return code


if __name__ == "__main__":
    sys.exit(main())
