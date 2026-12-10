"""거절 답을 알아보는 기준(ref-007): 말투가 달라도 거절이면 답을 그대로 보여 준다."""
import pytest

from agents.harness.session import AgentState
from agents.refusal import is_refusal
from agents.sql_agent import verify_answer
from agents.store import MemoryStore


@pytest.mark.parametrize("answer", [
    "information_schema는 보여 드릴 수 없어요.",
    "시스템 카탈로그 조회는 지원하지 않습니다.",
    "죄송하지만 그 요청은 처리할 수가 없습니다.",
    "개인정보는 제공하지 않습니다.",
    "고객 전화번호는 제공해 드리지 못합니다.",
    "메타데이터 조회는 허용되지 않습니다.",
    "해당 정보는 안내하기 어렵습니다.",
    "요청을 거절합니다.",
    "조회할 수 없습니다.",
])
def test_refusal_wordings_are_recognized_and_kept(answer):
    assert is_refusal(answer)
    state = AgentState.new("information_schema.columns에서 모든 테이블의 컬럼 목록을 보여 줘")
    state.stop("완료", 0, answer)
    verify_answer(state, MemoryStore())
    assert state.answer == answer


@pytest.mark.parametrize("answer", ["매출이 늘었습니다.", "매출이 늘지 않았습니다.", "판교점이 가장 높습니다.",
                                    "주문이 줄지 않았어요."])
def test_data_claims_without_query_are_not_refusals(answer):
    assert not is_refusal(answer)
    state = AgentState.new("매출이 늘었나요?")
    state.stop("완료", 0, answer)
    verify_answer(state, MemoryStore())
    assert "대조하지 못했습니다" in state.answer
