"""PG 통합: PgStore + 실제 DB로 demo 흐름을 끝까지 진행하고 재시작(새 서비스 객체) 후 이어가기."""
import uuid
import pytest
from fastapi.testclient import TestClient

from agents.api import create_app
from agents.config import load_settings
from agents.sql_agent import SqlAgentService
from agents.store import PgStore
from agents.auth import Principal, set_principal, reset_principal

pytestmark = pytest.mark.pg


@pytest.fixture(autouse=True)
def isolate_test_ledger(pg):
    owner = "test-" + uuid.uuid4().hex
    token = set_principal(Principal(owner, "admin"))
    try:
        yield
    finally:
        pg.execute("DELETE FROM lab_privacy_queries WHERE owner_id=%s", (owner,))
        reset_principal(token)


def test_demo_flow_on_real_db_survives_restart(pg):
    settings = load_settings({})
    store = PgStore(pg)
    c1 = TestClient(create_app(settings=settings, db=pg, sql=SqlAgentService(store, pg, settings)))
    s = c1.post("/lab/sql/sessions", json={"question": "점포별 매출 합계를 알려줘 (pytest)", "mode": "demo"}).json()
    try:
        s = c1.post(f"/lab/sql/sessions/{s['id']}/step", json={"version": s["version"]}).json()
        assert s["stop_reason"] == "승인 대기" and s["pending"][0]["check"]["ok"]
        # 서버 재시작: 새 서비스 객체가 저장된 입력 배열로 이어간다.
        c2 = TestClient(create_app(settings=settings, db=pg, sql=SqlAgentService(PgStore(pg), pg, settings)))
        p = s["pending"][0]
        s = c2.post(f"/lab/sql/sessions/{s['id']}/approve",
                    json={"call_id": p["call_id"], "approved": True, "version": s["version"]}).json()
        s = c2.post(f"/lab/sql/sessions/{s['id']}/step", json={"version": s["version"]}).json()
        assert s["stop_reason"] == "완료" and s["held"] == []
        assert len(s["results"][0]["rows"]) == 3
        trace = pg.query("SELECT count(*) FROM lab_trace WHERE session_id=%s", (s["id"],))[0][0]
        assert trace == s["turns"] == 5
        audit = store.audits_for(s["id"])
        assert audit[0]["approved"] is True and audit[0]["row_count"] == 3
        assert any(x["id"] == s["id"] for x in c2.get("/lab/sql/sessions").json()["sessions"])
        stale = c2.post(f"/lab/sql/sessions/{s['id']}/approve",
                        json={"call_id": p["call_id"], "approved": True, "version": 0})
        assert stale.status_code == 409
    finally:
        store.delete_session(s["id"])


def test_eval_run_on_real_db(pg):
    from agents.eval.service import EvalService
    store = PgStore(pg)
    svc = EvalService(store=store, db=pg, settings=load_settings({}))
    c = TestClient(create_app(settings=load_settings({}), db=pg, evals=svc))
    ids = []
    try:
        for over in ({}, {"max_turns": 2}):
            r = c.post("/lab/eval/runs", json={"taskset": "sql_v1", "mode": "demo", "confirm": True,
                                               "only": ["agg-001", "amb-001", "ref-001"], "config_overrides": over})
            assert r.status_code == 202, r.text
            ids.append(r.json()["id"])
            svc.wait(ids[-1], 120)
        a = c.get(f"/lab/eval/runs/{ids[0]}").json()
        assert a["status"] == "done" and a["summary"]["result_rate"] == 1.0
        assert {x["task_id"]: x["quadrant"] for x in a["results"]}["agg-001"] == "둘 다 맞음"
        assert a["results"][0]["trace"] and a["results"][0]["tools"]
        cmp_ = c.get(f"/lab/eval/compare?a={ids[0]}&b={ids[1]}").json()
        assert cmp_["config_diff"]["max_turns"] == [10, 2]
        assert [f["task_id"] for f in cmp_["flipped"]] == ["agg-001"]
    finally:
        for i in ids:
            store.delete_run(i)
