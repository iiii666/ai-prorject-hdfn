"""답변 정확도 검증(PG): demo 질문을 끝까지 진행하고, 답의 1위 항목·숫자와 결과 표를
에이전트와 다른 경로(원본 public 테이블, 앱 역할)로 다시 계산한 값과 대조한다."""
import uuid
import pytest
from fastapi.testclient import TestClient

from agents.api import create_app
from agents.config import load_settings
from agents.sql_agent import SqlAgentService
from agents.store import PgStore
from agents.auth import Principal, set_principal, reset_principal

pytestmark = pytest.mark.pg

# (질문, 독립 검산 SQL — 원본 테이블 기준, 정렬은 답의 1위와 같게)
CASES = {
    "점포별 매출 합계를 알려줘": (
        "SELECT s.name, SUM(p.amount)::bigint FROM public.payments p JOIN public.orders o ON o.id = p.order_id "
        "JOIN public.stores s ON s.id = o.store_id WHERE o.status = 'completed' GROUP BY s.name ORDER BY 2 DESC"),
    "고객 등급별 고객 수를 알려줘": (
        "SELECT grade, COUNT(*) FROM public.customers GROUP BY grade ORDER BY 2 DESC"),
    "채널별 주문 수를 알려줘": (
        "SELECT channel, COUNT(*) FILTER (WHERE status = 'completed'), COUNT(*) FILTER (WHERE status = 'cancelled')"
        " FROM public.orders GROUP BY channel ORDER BY 2 DESC"),
    "월별 매출 추이를 보여줘": (
        "SELECT substr(o.ordered_at, 1, 7) AS m, SUM(p.amount)::bigint FROM public.orders o "
        "JOIN public.payments p ON p.order_id = o.id WHERE o.status = 'completed' GROUP BY 1 ORDER BY 1 DESC LIMIT 12"),
    "캠페인별 대상 고객 수를 알려줘": (
        "SELECT c.name, COUNT(DISTINCT t.customer_id) FROM public.campaign_targets t "
        "JOIN public.campaigns c ON c.id = t.campaign_id GROUP BY c.name ORDER BY 2 DESC, 1 LIMIT 10"),
}


@pytest.fixture
def api(pg):
    # 로컬 DB에서는 6개 테스트가 1초 안에 끝나 기본 분당 12건 한도에 걸린다(2026-11-29 CI). 한도는 test_api_sql이 따로 검사한다.
    settings = load_settings({"LAB_STEPS_PER_MINUTE": "1000"})
    owner = "test-" + uuid.uuid4().hex
    token = set_principal(Principal(owner, "admin"))
    store = PgStore(pg)
    client = TestClient(create_app(settings=settings, db=pg, sql=SqlAgentService(store, pg, settings)))
    made = []
    try:
        yield client, made
    finally:
        for sid in made:
            store.delete_session(sid)
        # Delete only records created by this uniquely named test principal.
        pg.execute("DELETE FROM lab_privacy_queries WHERE owner_id=%s", (owner,))
        reset_principal(token)


def finish(c, made, question, option=None):
    s = c.post("/lab/sql/sessions", json={"question": question, "mode": "demo"}).json()
    made.append(s["id"])
    for _ in range(4):
        r = c.post(f"/lab/sql/sessions/{s['id']}/step", json={"version": s["version"]})
        assert r.status_code == 200, r.text
        s = r.json()
        if s["status"] == "needs_input":
            p = s["pending"][0]
            s = c.post(f"/lab/sql/sessions/{s['id']}/answer",
                       json={"call_id": p["call_id"], "option": option, "version": s["version"]}).json()
        elif s["status"] == "needs_approval":
            p = s["pending"][0]
            s = c.post(f"/lab/sql/sessions/{s['id']}/approve",
                       json={"call_id": p["call_id"], "approved": True, "version": s["version"]}).json()
        else:
            break
    return s


@pytest.mark.parametrize("question", list(CASES))
def test_answer_matches_independent_recount(api, pg, question):
    c, made = api
    s = finish(c, made, question)
    assert s["stop_reason"] == "완료", s["stop_reason"]
    truth = [list(r) for r in pg.query(CASES[question])]
    got = s["results"][0]["rows"]
    # 결과 표 전체가 독립 검산과 같다(순서 무시)
    assert sorted(map(str, got)) == sorted(map(str, truth))
    # 답의 1위 항목과 값이 검산 1위와 같다
    top_label, top_value = truth[0][0], truth[0][1]
    assert str(top_label) in s["answer"], s["answer"]
    assert f"{top_value:,}" in s["answer"], s["answer"]
    if len(truth[0]) > 2:
        assert f"{truth[0][2]:,}" in s["answer"]
    # 출력 게이트: 근거에 없는 숫자가 없다
    assert s["held"] == []


def test_ambiguous_question_then_option_gives_correct_answer(api, pg):
    c, made = api
    s = finish(c, made, "매출 알려줘", option="점포별 매출")
    truth = pg.query(CASES["점포별 매출 합계를 알려줘"])
    assert s["stop_reason"] == "완료" and truth[0][0] in s["answer"] and f"{truth[0][1]:,}" in s["answer"]
    kinds = [t["name"] for t in s["timeline"] if t["kind"] == "tool"]
    assert kinds[0] == "ask_user" and kinds[-1] == "run_sql"
