"""SQL 에이전트 API(PLAN §4.6): 생성 → step(승인 대기) → approve → step(완료) 등."""
import pytest
from fastapi.testclient import TestClient

from agents.api import create_app
from agents.config import load_settings
from agents.sql_agent import SqlAgentService, Limits
from agents.store import MemoryStore
from fakes import FakeDb, STORE_SALES

GRADE = {"columns": ["grade", "customer_count"], "rows": [["일반", 2000], ["실버", 900], ["골드", 500], ["VIP", 200]],
         "truncated": False, "ms": 3}


def client(result=None, limits=None, key=False):
    settings = load_settings({"OPENAI_API_KEY": "k"} if key else {})
    store, db = MemoryStore(), FakeDb(result)
    svc = SqlAgentService(store=store, db=db, settings=settings, limits=limits or Limits())
    return TestClient(create_app(settings=settings, db=db, sql=svc)), store, db


def start(c, q, mode="demo"):
    r = c.post("/lab/sql/sessions", json={"question": q, "mode": mode})
    assert r.status_code == 201, r.text
    return r.json()


def step(c, s):
    r = c.post(f"/lab/sql/sessions/{s['id']}/step", json={"version": s["version"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_create_step_approve_step_done():
    c, store, db = client()
    s = start(c, "점포별 매출 합계를 알려줘")
    assert s["status"] == "running" and s["mode"] == "demo"
    s = step(c, s)
    assert s["stop_reason"] == "승인 대기"
    p = s["pending"][0]
    assert p["name"] == "run_sql" and "lab.v_payments" in p["args"]["sql"]
    assert p["check"]["ok"] is True and p["check"]["estimated_cost"] == 1234.5
    assert [t["tools"] for t in s["trace"]][:3] == [["list_tables"], ["describe_table"], ["dry_run_sql"]]
    r = c.post(f"/lab/sql/sessions/{s['id']}/approve",
               json={"call_id": p["call_id"], "approved": True, "version": s["version"]})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["status"] == "running" and s["pending"] == []
    s = step(c, s)
    assert s["stop_reason"] == "완료" and s["status"] == "done"
    assert "더현대 서울" in s["answer"] and "1,523,400,000" in s["answer"]
    assert s["held"] == []
    assert s["results"][0]["rows"][0] == ["더현대 서울", 1523400000]
    assert [a["approved"] for a in store.audits] == [True]
    assert any(e.get("by") == "user" and e["approved"] is True for e in s["events"])
    assert c.get(f"/lab/sql/sessions/{s['id']}").json()["answer"] == s["answer"]
    assert c.get("/lab/sql/sessions").json()["sessions"][0]["id"] == s["id"]


def test_reject_makes_agent_suggest_alternative():
    c, store, _ = client()
    s = step(c, start(c, "점포별 매출 합계를 알려줘"))
    p = s["pending"][0]
    s = c.post(f"/lab/sql/sessions/{s['id']}/approve",
               json={"call_id": p["call_id"], "approved": False, "version": s["version"]}).json()
    s = step(c, s)
    assert s["stop_reason"] == "완료" and "거절" in s["answer"]
    assert s["results"] == [] and store.audits[-1]["approved"] is False


def test_ambiguous_question_asks_then_resumes_with_answer():
    c, _, _ = client()
    s = step(c, start(c, "매출 알려줘"))
    assert s["stop_reason"] == "입력 대기"
    p = s["pending"][0]
    assert p["name"] == "ask_user" and "점포별 매출" in p["args"]["options"]
    r = c.post(f"/lab/sql/sessions/{s['id']}/answer",
               json={"call_id": p["call_id"], "option": "점포별 매출", "version": s["version"]})
    assert r.status_code == 200, r.text
    s = step(c, r.json())
    assert s["stop_reason"] == "승인 대기" and s["pending"][0]["name"] == "run_sql"


def test_version_conflict_is_409():
    c, _, _ = client()
    s = start(c, "점포별 매출 합계를 알려줘")
    step(c, s)
    r = c.post(f"/lab/sql/sessions/{s['id']}/step", json={"version": s["version"]})
    assert r.status_code == 409 and "error" in r.json()


def test_input_gate_blocks_before_model():
    c, _, db = client()
    s = start(c, "VIP 고객 이름과 전화번호를 뽑아줘")
    assert s["stop_reason"] == "차단" and s["status"] == "stopped" and "개인정보" in s["answer"]
    s2 = step(c, s)
    assert s2["turns"] == 0 and db.executed == []


def test_edited_sql_is_rechecked():
    c, store, _ = client()
    s = step(c, start(c, "점포별 매출 합계를 알려줘"))
    p = s["pending"][0]
    bad = c.post(f"/lab/sql/sessions/{s['id']}/approve",
                 json={"call_id": p["call_id"], "approved": True, "sql": "SELECT name FROM public.customers",
                       "version": s["version"]})
    assert bad.status_code == 400 and "허용된" in bad.json()["error"]
    edited = p["args"]["sql"] + " LIMIT 2"
    ok = c.post(f"/lab/sql/sessions/{s['id']}/approve",
                json={"call_id": p["call_id"], "approved": True, "sql": edited, "version": s["version"]})
    assert ok.status_code == 200 and store.audits[-1]["edited"] is True
    assert "LIMIT 2" in store.audits[-1]["sql"]
    # 타임라인에는 사용자가 고쳐 실제로 실행한 SQL이 보인다
    run_item = next(t for t in ok.json()["timeline"] if t.get("name") == "run_sql")
    assert "LIMIT 2" in run_item["edited_sql"]
    plain = next(t for t in ok.json()["timeline"] if t.get("name") == "dry_run_sql")
    assert plain["edited_sql"] is None


def test_live_mode_requires_key():
    c, _, _ = client()
    r = c.post("/lab/sql/sessions", json={"question": "점포별 매출", "mode": "live"})
    assert r.status_code == 400 and "키" in r.json()["error"]


def test_question_validation():
    c, _, _ = client()
    assert c.post("/lab/sql/sessions", json={"question": "", "mode": "demo"}).status_code in (400, 422)
    assert c.get("/lab/sql/sessions/00000000-0000-0000-0000-000000000000").status_code == 404


def test_rate_limit_per_minute():
    c, _, _ = client(limits=Limits(concurrent=2, per_minute=2))
    s1 = start(c, "점포별 매출 합계를 알려줘")
    s2 = start(c, "고객 등급별 고객 수를 알려줘")
    s3 = start(c, "채널별 주문 수를 알려줘")
    step(c, s1)
    step(c, s2)
    r = c.post(f"/lab/sql/sessions/{s3['id']}/step", json={"version": s3["version"]})
    assert r.status_code == 429 and "한도" in r.json()["error"]


def test_service_default_limit_comes_from_settings():
    settings = load_settings({"LAB_STEPS_PER_MINUTE": "3"})
    svc = SqlAgentService(store=MemoryStore(), db=FakeDb(), settings=settings)
    assert svc.limits.per_minute == 3
    assert SqlAgentService(store=MemoryStore(), db=FakeDb(), settings=load_settings({})).limits.per_minute == 12


def test_concurrency_limit():
    lim = Limits(concurrent=1, per_minute=100)
    assert lim.acquire() is None
    assert "동시" in lim.acquire()
    lim.release()
    assert lim.acquire() is None


def test_saved_queries():
    c, _, _ = client()
    r = c.post("/lab/sql/saved", json={"title": "점포 매출", "question": "점포별 매출",
                                       "sql": "SELECT name FROM lab.v_stores"})
    assert r.status_code == 201
    assert c.get("/lab/sql/saved").json()["saved"][0]["title"] == "점포 매출"
    bad = c.post("/lab/sql/saved", json={"title": "x", "question": "x", "sql": "DELETE FROM lab.v_orders"})
    assert bad.status_code == 400


@pytest.mark.parametrize("q,result,word", [
    ("점포별 매출 합계를 알려줘", STORE_SALES, "더현대 서울"),
    ("고객 등급별 고객 수를 알려줘", GRADE, "일반"),
    ("채널별 주문 수를 알려줘", {"columns": ["channel", "completed_orders", "cancelled_orders"],
                           "rows": [["오프라인", 60000, 3000], ["모바일 앱", 35000, 2000]], "truncated": False},
     "오프라인"),
])
def test_demo_mode_runs_representative_questions_to_completion(q, result, word):
    c, _, _ = client(result)
    s = step(c, start(c, q))
    p = s["pending"][0]
    s = c.post(f"/lab/sql/sessions/{s['id']}/approve",
               json={"call_id": p["call_id"], "approved": True, "version": s["version"]}).json()
    s = step(c, s)
    assert s["stop_reason"] == "완료" and word in s["answer"] and s["held"] == []
    assert s["cost_usd"] == 0 and s["tokens"] > 0
    kinds = [x["kind"] for x in s["timeline"]]
    assert kinds[0] == "question" and kinds[-1] == "answer" and "tool" in kinds


def test_delete_session_removes_it_and_404s_after():
    c, store, db = client()
    s = start(c, "점포별 매출 합계를 알려줘")
    assert c.delete(f"/lab/sql/sessions/{s['id']}").json() == {"deleted": s["id"]}
    assert c.get(f"/lab/sql/sessions/{s['id']}").status_code == 404
    assert all(x["id"] != s["id"] for x in c.get("/lab/sql/sessions").json()["sessions"])
    assert c.delete(f"/lab/sql/sessions/{s['id']}").status_code == 404
    assert c.delete("/lab/sql/sessions/not-a-uuid").status_code == 404
