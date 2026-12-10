"""같은 질문(세션) 안의 SQL 재시도는 보호 기간에 걸리지 않고, 다른 세션·사용자는 여전히 막힌다."""
import pytest

from agents.sql_agent import _explain_budget_stop
from agents.store import MemoryStore, PrivacyLimit, SESSION_REPEAT_LIMIT, privacy_decision

FAM = ["customer-aggregate"]


def reserve(store, fp, session_id, done=True):
    lease = store.privacy_reserve(fp, FAM, 3600, session_id=session_id)
    if done and not lease["cached"]:
        store.privacy_complete(lease["id"], {"rows": [fp]})
    return lease


def test_same_session_can_retry_with_different_sql_up_to_limit():
    store = MemoryStore()
    for i in range(SESSION_REPEAT_LIMIT):
        assert not reserve(store, f"fp{i}", "s1")["cached"]
    with pytest.raises(PrivacyLimit):
        reserve(store, "fp-extra", "s1")


def test_same_session_same_sql_reuses_stored_result():
    store = MemoryStore()
    reserve(store, "a", "s1")
    reserve(store, "b", "s1")
    assert reserve(store, "a", "s1")["cached"]


def test_other_session_is_still_blocked():
    store = MemoryStore()
    reserve(store, "a", "s1")
    with pytest.raises(PrivacyLimit):
        reserve(store, "b", "s2")
    with pytest.raises(PrivacyLimit):
        reserve(store, "b", None)


def test_other_session_row_in_overlap_blocks_the_retry():
    store = MemoryStore()
    reserve(store, "a", "s1")
    store.privacy_queries[0]["session_id"] = "s2"   # 다른 세션의 조회가 겹쳐 있다
    with pytest.raises(PrivacyLimit):
        reserve(store, "b", "s1")


def test_failed_attempts_do_not_use_up_the_session_limit():
    rows = [{"fingerprint": f"f{i}", "owner_id": "u", "state": "failed", "session_id": "s"} for i in range(5)]
    assert privacy_decision(rows, "new", "u", "s") == ("allow", None)


def test_other_owner_is_blocked_even_with_same_session_id():
    rows = [{"fingerprint": "a", "owner_id": "u1", "state": "complete", "session_id": "s"}]
    assert privacy_decision(rows, "b", "u2", "s") == ("block", None)


class Stopped:
    def __init__(self, reason, events):
        self.stop_reason, self.events, self.answer, self.answer_warning = reason, events, None, None


def test_budget_stop_with_blocks_explains_the_last_reason():
    s = Stopped("반복 예산", [{"tool": "sqlguard", "reason": "윈도 함수는 지원하지 않는다"}])
    _explain_budget_stop(s)
    assert "윈도 함수는 지원하지 않는다" in s.answer and "개인정보 보호 규칙" in s.answer
    assert "1번 차단" in s.answer_warning


def test_budget_stop_without_blocks_still_gives_an_answer():
    s = Stopped("비용 예산", [])
    _explain_budget_stop(s)
    assert "비용 예산" in s.answer
