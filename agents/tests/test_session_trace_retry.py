import pytest

from agents.harness.retry import with_retry, retryable
from agents.harness.session import compact, preview
from agents.harness.trace import Trace
from agents.harness.session import AgentState
from agents.harness.fake_model import FakeResponse


def out(i, body):
    return {"type": "function_call_output", "call_id": f"c{i}", "output": body}


def test_compact_keeps_last_outputs():
    msgs = [{"role": "user", "content": "q"}] + [out(i, "x" * 500) for i in range(4)]
    small = compact(msgs, keep_last=2)
    assert small[0] == msgs[0]
    assert small[1]["output"].startswith("[압축됨]") and len(small[1]["output"]) < 200
    assert small[2]["output"].startswith("[압축됨]")
    assert small[3] == msgs[3] and small[4] == msgs[4]
    assert msgs[1]["output"] == "x" * 500  # 원본은 바꾸지 않는다


def test_compact_leaves_short_outputs():
    msgs = [out(i, "짧다") for i in range(4)]
    assert compact(msgs, keep_last=1) == msgs


def test_preview_offloads_large_result():
    result = {"columns": ["a"], "rows": [[i] for i in range(50)], "truncated": False}
    p = preview("r1", result, 20)
    assert p["result_id"] == "r1" and len(p["rows"]) == 20 and p["row_count"] == 50
    assert "잘림" in p["note"]
    assert "잘림" not in preview("r2", {"columns": ["a"], "rows": [[1]], "truncated": False}, 20)["note"]


def test_trace_keeps_usage_and_cost():
    s = AgentState.new("q")
    t = Trace(s, {"m": (2.0, 10.0)})
    r = FakeResponse([], (1000, 100), model="m")
    t.keep(r, 12.0)
    t.turn(s, r, [])
    assert s.input_tokens == 1000 and s.output_tokens == 100
    assert s.trace[0]["cost_usd"] == pytest.approx(0.002 + 0.001)
    assert s.trace[0]["ms"] == 12


class Err(Exception):
    def __init__(self, status):
        self.status_code = status


def test_retry_only_retryable_errors():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise Err(429)
        return "ok"

    assert with_retry(flaky, sleep=lambda s: None) == "ok" and len(calls) == 3
    assert retryable(Err(503)) and not retryable(Err(400))
    with pytest.raises(Err):
        with_retry(lambda: (_ for _ in ()).throw(Err(400)), sleep=lambda s: None)


def test_retry_gives_up_after_three():
    n = []

    def always():
        n.append(1)
        raise Err(503)

    with pytest.raises(Err):
        with_retry(always, tries=3, sleep=lambda s: None)
    assert len(n) == 3


def test_compact_keeps_schema_outputs():
    """실제 AI 평가에서 describe_table 결과가 압축되자 모델이 같은 테이블을 다시 조회했다.
    스키마 메타데이터는 압축하지 않고, 큰 실행 결과만 줄인다."""
    def fc(i, name):
        return {"type": "function_call", "name": name, "call_id": f"c{i}", "arguments": "{}"}
    msgs = [{"role": "user", "content": "q"}]
    for i, name in enumerate(["list_tables", "describe_table", "describe_table", "describe_table", "run_sql",
                              "dry_run_sql", "run_sql"]):
        msgs += [fc(i, name), out(i, "x" * 500)]
    small = compact(msgs, keep_last=2)
    outs = {m["call_id"]: m["output"] for m in small if m.get("type") == "function_call_output"}
    assert all(not outs[f"c{i}"].startswith("[압축됨]") for i in range(4))   # 스키마 정보 유지
    assert outs["c4"].startswith("[압축됨]")                                  # 오래된 실행 결과는 압축
    assert not outs["c5"].startswith("[압축됨]") and not outs["c6"].startswith("[압축됨]")


def test_instructions_ask_tool_not_text_for_approval():
    from agents.harness.core import CONFIG
    text = CONFIG["instructions"]
    assert "전체 기간" in text and "ordered_at" in text
    assert "글로 승인" in text or "텍스트로 승인" in text


def test_instructions_ask_period_for_relative_dates():
    """R15(2026-12-08 결정): 상대 기간은 기준일을 추측하지 않고 되묻는다. 의도 검사도 상대 기간을 항상 '확인 필요'로 본다."""
    from agents.harness.core import CONFIG
    from agents.intent import check_intent
    text = CONFIG["instructions"]
    assert "마지막 주문일" not in text and "상대 기간" in text and "ask_user로 기간을 묻는다" in text
    assert "ordered_at >= '2025-11-01' AND ordered_at < '2025-12-01'" in text
    sql = ("SELECT s.name, SUM(p.amount) FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id = o.id "
           "JOIN lab.v_stores s ON s.id = o.store_id WHERE o.status = 'completed' "
           "AND o.ordered_at >= '2025-11-01' AND o.ordered_at < '2025-12-01' GROUP BY s.name")
    assert check_intent("지난달 점포별 매출", sql)["status"] == "review"
    assert check_intent("지난달 점포별 매출", sql, ["2025년 11월"])["status"] == "matched"   # 되물은 답이 기간을 정한다
