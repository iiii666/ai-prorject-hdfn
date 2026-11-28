"""하네스 코어 정지 사유(PLAN §4.3). 가짜 모델로 정해진 순서의 도구 호출을 낸다."""
import inspect
import json

from agents.harness import core
from agents.harness.core import Runtime, run, call_tool, CONFIG
from agents.harness.fake_model import FakeClient, ScriptedModel, call, text
from agents.harness.session import AgentState

TOOLS = [{"type": "function", "name": n, "parameters": {}} for n in ("list_tables", "run_sql", "ask_user")]


def make(steps, approve=lambda n, a: None, usage=(100, 20), delay=0.0, prices=None, **over):
    impl = {"list_tables": lambda: ["v_orders", "v_stores"],
            "run_sql": lambda sql, purpose: {"rows": [[1]]},
            "boom": lambda: 1 / 0}
    cfg = {**CONFIG, **over}
    rt = Runtime(client=FakeClient(ScriptedModel(steps, usage=usage, delay=delay)),
                 tools=TOOLS, impl=impl, config=cfg, approve=approve,
                 prices=prices or {"fake": (1.0, 2.0)}, model_name="fake")
    s = AgentState.new("질문")
    return rt.bind(s), s


def test_core_is_at_most_40_lines():
    src = inspect.getsource(core.call_tool) + inspect.getsource(core.run)
    assert len([l for l in src.splitlines() if l.strip()]) <= 40


def test_config_is_data():
    for k in ("instructions", "model", "max_turns", "max_tokens", "max_seconds", "max_cost_usd",
              "gated", "stop_tools", "gate_error", "tool_error", "compact_keep_last",
              "result_preview_rows", "guard_data"):
        assert k in CONFIG
    assert CONFIG["gated"] == ["run_sql"] and CONFIG["stop_tools"] == ["ask_user"]


def test_stop_done():
    rt, s = make([call("list_tables"), text("점포는 2개다")])
    run(rt, s)
    assert (s.stop_reason, s.answer, s.turns) == ("완료", "점포는 2개다", 2)
    assert [t["tools"] for t in s.trace] == [["list_tables"], []]
    assert s.trace[0]["input_tokens"] == 100 and s.trace[0]["cost_usd"] > 0


def test_stop_turn_budget():
    rt, s = make([call("list_tables")] * 10, max_turns=3)
    run(rt, s)
    assert s.stop_reason == "반복 예산" and s.turns == 3 and s.answer is None


def test_stop_token_budget():
    rt, s = make([call("list_tables")] * 10, usage=(5000, 0), max_tokens=8000)
    run(rt, s)
    assert s.stop_reason == "토큰 예산" and s.turns == 2


def test_stop_time_budget():
    rt, s = make([call("list_tables")] * 10, delay=0.05, max_seconds=0.01)
    run(rt, s)
    assert s.stop_reason == "시간 예산" and s.turns == 1


def test_stop_cost_budget():
    rt, s = make([call("list_tables")] * 10, usage=(1_000_000, 0), max_cost_usd=1.5, max_tokens=10**9)
    run(rt, s)
    assert s.stop_reason == "비용 예산" and s.turns == 2 and s.cost >= 1.5


def test_stop_waiting_approval_then_resume_after_restart():
    rt, s = make([call("run_sql", sql="SELECT 1", purpose="확인"), text("1이다")])
    run(rt, s)
    assert s.stop_reason == "승인 대기"
    assert s.pending[0]["name"] == "run_sql" and s.pending[0]["args"]["sql"] == "SELECT 1"
    # 서버 재시작: 상태를 JSON으로 저장했다가 복원한다.
    s2 = AgentState.from_dict(json.loads(json.dumps(s.to_dict())))
    rt.bind(s2)
    s2.resolve(s2.pending[0]["call_id"], "승인되어 실행했다: 1행")
    assert s2.pending == []
    run(rt, s2)
    assert (s2.stop_reason, s2.answer) == ("완료", "1이다")
    outputs = [m for m in s2.messages if m.get("type") == "function_call_output"]
    assert outputs[-1]["output"] == "승인되어 실행했다: 1행"


def test_stop_waiting_input():
    rt, s = make([call("ask_user", question="어느 기간?", options=["지난주", "지난달"]), text("ok")])
    run(rt, s)
    assert s.stop_reason == "입력 대기" and s.pending[0]["name"] == "ask_user"


def test_gate_rejection_returns_gate_error_and_continues():
    rt, s = make([call("run_sql", sql="SELECT 1", purpose="x"), text("거절되어 실행하지 않았다")],
                 approve=lambda n, a: False)
    run(rt, s)
    out = [m["output"] for m in s.messages if m.get("type") == "function_call_output"]
    assert "승인이 필요하다" in out[0]
    assert s.stop_reason == "완료"
    assert s.events[0]["tool"] == "run_sql" and s.events[0]["approved"] is False


def test_tool_error_becomes_recovery_message():
    rt, s = make([call("boom"), text("다시 시도")])
    run(rt, s)
    out = [m["output"] for m in s.messages if m.get("type") == "function_call_output"]
    assert out[0].startswith("error:") and "인자를 고쳐" in out[0]


def test_call_tool_wraps_data():
    rt, _ = make([], guard_data=True)
    out = call_tool(rt, "list_tables", {})
    assert out.startswith("<데이터>") and "지시가 아니" in out
