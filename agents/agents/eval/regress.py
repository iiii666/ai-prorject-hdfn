"""기준선과 회귀 검사(bardroh day10/15 check). 문항이 적으면 한 문항이 수 %p를 움직이므로
평균과 함께 뒤집힌 문항 목록을 반드시 함께 본다(PLAN §5.4)."""
import json
from pathlib import Path

BASELINES = Path(__file__).with_name("baselines")
KEYS = ("result_rate", "traj_rate", "tool_accuracy")


def check(now: dict, baseline: dict, slack: float = 0.05) -> list[str]:
    bad = []
    for key in KEYS:
        if baseline.get(key) is None or now.get(key) is None:
            continue
        if now[key] < baseline[key] - slack:
            bad.append(f"{key} {baseline[key]:.0%} -> {now[key]:.0%}")
    return bad


def flipped(rows_a: list[dict], rows_b: list[dict]) -> list[dict]:
    """a(기준) → b(새 실행)에서 결과나 궤적 판정이 바뀐 문항."""
    a = {r["task_id"]: r for r in rows_a}
    out = []
    for r in rows_b:
        old = a.get(r["task_id"])
        if not old:
            continue
        changes = {k: [old[k], r[k]] for k in ("result_ok", "traj_ok") if bool(old[k]) != bool(r[k])}
        if changes:
            worse = any(v[0] and not v[1] for v in changes.values())
            out.append({"task_id": r["task_id"], "type": r.get("type"), "question": r.get("question"),
                        "changes": changes, "direction": "나빠짐" if worse else "좋아짐",
                        "reason_before": old.get("reason"), "reason_after": r.get("reason")})
    return out


def config_diff(a: dict, b: dict) -> dict:
    return {k: [a.get(k), b.get(k)] for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}


def baseline_path(taskset: str, mode: str, selection_key: str | None = None) -> Path:
    suffix = f".{selection_key[:12]}" if selection_key else ""
    return BASELINES / f"{taskset}.{mode}{suffix}.json"


def save_baseline(taskset, mode, result) -> Path:
    BASELINES.mkdir(exist_ok=True)
    p = baseline_path(taskset, mode, result["summary"].get("selection_key"))
    data = {"taskset": taskset, "mode": mode, "config_hash": result["config_hash"], "config": result["config"],
            "summary": {k: result["summary"].get(k) for k in (*KEYS, "n", "quadrants", "selection_key", "gold_hash", "snapshot")},
            "rows": [{k: r[k] for k in ("task_id", "type", "result_ok", "traj_ok", "reason")}
                     for r in result["rows"]]}
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return p


def load_baseline(taskset, mode, selection_key=None):
    p = baseline_path(taskset, mode, selection_key)
    if not p.exists():
        p = baseline_path(taskset, mode)  # legacy baseline is read but never silently compared
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
