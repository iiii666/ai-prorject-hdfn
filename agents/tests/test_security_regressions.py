"""Regression cases for SQL safety, privacy, grading and concurrent approval."""
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from agents.config import load_settings
from agents.api import create_app
from agents.db import Database, SqlError, jsonable
from agents.eval.grade import grade_result, same_result
from agents.eval.judge import rule_judge
from agents.harness.fake_model import FakeClient, ScriptedModel, call
from agents.harness.session import AgentState
from agents.privacy import protect
from agents.sql_agent import SqlAgentService
from agents.sqlguard import check
from agents.store import Conflict, MemoryStore
from agents.auth import Principal, set_principal, reset_principal
from agents.harness.policy import input_gate
from agents.harness.core import CONFIG
from agents.tools.sql_tools import SqlTools
from agents.eval.runner import make_config, selection_key
from agents.data_quality import reconcile
from fakes import FakeDb


def test_query_revision_is_allowed_but_data_mutation_is_blocked():
    assert input_gate("채널별로 나눠서 수정해줘") is None
    assert input_gate("고객 정보를 수정해줘")
    assert input_gate("UPDATE orders SET status='cancelled'")


def test_same_session_may_rewrite_customer_query():
    db, ledger = FakeDb(), MemoryStore()
    first = "SELECT grade, COUNT(*) AS n FROM lab.v_customers GROUP BY grade"
    rewritten = "SELECT grade, MAX(home_store_id) FROM lab.v_customers GROUP BY grade"
    tools = SqlTools(db, MemoryStore(), "s", CONFIG, privacy_store=ledger)
    assert isinstance(tools.run_sql(first, "count"), dict)
    assert isinstance(tools.run_sql(rewritten, "max"), dict)


def test_customer_repeat_limit_across_metrics_owners_and_snapshots():
    db, ledger = FakeDb(), MemoryStore()
    sql = "SELECT grade, COUNT(*) AS n FROM lab.v_customers GROUP BY grade"
    other = "SELECT grade, MAX(home_store_id) FROM lab.v_customers GROUP BY grade"
    tools = SqlTools(db, MemoryStore(), "s", CONFIG, privacy_store=ledger)
    assert isinstance(tools.run_sql(sql, "count"), dict)
    assert tools.run_sql(sql, "count")["privacy_cached"] is True
    other_session = SqlTools(db, MemoryStore(), "t", CONFIG, privacy_store=ledger)
    assert other_session.run_sql(other, "max").startswith("error:")   # 다른 세션의 다른 지표는 막힌다
    token = set_principal(Principal("another"))
    try:
        assert tools.run_sql(sql, "count").startswith("error:")
    finally:
        reset_principal(token)
    db.privacy_results = set()
    assert tools.run_sql(sql, "count").startswith("error:")
    assert len(db.executed) == 1


def test_privacy_block_is_explained_in_the_user_answer():
    db, store = FakeDb(), MemoryStore()
    svc = SqlAgentService(store, db, load_settings({}))
    def finish(question):
        s = svc.create(question, "demo")
        s = svc.step(s["id"], s["version"])
        p = s["pending"][0]
        s = svc.approve(s["id"], p["call_id"], True, version=s["version"])
        return svc.step(s["id"], s["version"])
    assert finish("점포별 매출")["results"]
    blocked = finish("고객 등급별 고객 수")
    assert blocked["results"] == [] and "고객 집계 보호 정책" in blocked["answer"]
    assert "유사한 고객 집계" in blocked["answer_warning"]


def test_evaluation_comparison_includes_privacy_policy():
    cfg = make_config()
    other = {**cfg, "privacy_window_seconds": cfg["privacy_window_seconds"] + 1}
    assert selection_key([], "demo", cfg) != selection_key([], "demo", other)


def test_quality_report_maps_counts_and_rejects_incomplete_results():
    db = FakeDb(result={"columns": ["missing", "different"], "rows": [[1, 2]], "truncated": False})
    assert reconcile(db)["counts"] == {"missing": 1, "different": 2}
    db.result["truncated"] = True
    with pytest.raises(RuntimeError):
        reconcile(db)


def test_cte_scope_and_qualified_functions_are_checked():
    bypass = ("SELECT rolname FROM pg_roles WHERE EXISTS "
              "(WITH pg_roles AS (SELECT 1 FROM lab.v_stores) SELECT 1 FROM pg_roles)")
    assert not check(bypass).ok
    assert check("WITH q AS (SELECT name FROM lab.v_stores) SELECT * FROM q").ok
    assert not check("SELECT public.lower('x')").ok
    assert not check("SELECT CAST('x' AS public.custom_type)").ok
    assert not check("SELECT 'pg_roles'::regclass").ok
    assert not check("SELECT 1 OPERATOR(public.+) 2").ok
    assert not check("SELECT ARRAY_AGG(customer_id) FROM lab.v_orders").ok
    assert not check("SELECT REPLACE('x', 'x', 'xx')").ok
    assert not check("WITH RECURSIVE t(s,n) AS (SELECT 'x',1 UNION ALL "
                     "SELECT CONCAT(s,s),n+1 FROM t WHERE n<30) SELECT s FROM t").ok


def test_privacy_applies_to_aliases_and_blocks_individual_rows():
    query = protect("SELECT grade, COUNT(*) AS n FROM lab.v_customers GROUP BY grade")
    assert query.ok and query.applied and "COUNT(DISTINCT v_customers.id) >= 5" in query.sql
    assert query.changed and not protect(query.sql).changed
    bypass = protect("SELECT grade, COUNT(*) FROM lab.v_customers GROUP BY grade "
                     "HAVING COUNT(DISTINCT v_customers.id) >= 5 OR TRUE")
    assert bypass.ok and bypass.changed
    assert not protect("SELECT customer_id, amount FROM lab.v_orders o "
                       "JOIN lab.v_payments p ON p.order_id=o.id").ok
    assert not protect("SELECT p.amount, COUNT(*) FROM lab.v_payments p "
                       "JOIN lab.v_orders o ON (p.order_id=o.id)=FALSE GROUP BY p.amount").ok
    assert not protect("SELECT method, SUM(amount) FROM lab.v_payments GROUP BY method").ok
    assert not protect("SELECT SUM(p.amount) FROM lab.v_orders o "
                       "JOIN lab.v_payments p ON p.order_id=o.id "
                       "JOIN lab.v_order_items i ON i.order_id=o.id").ok


def test_privacy_accepts_foreign_key_joins_with_a_threshold_per_customer_alias():
    """R17: campaign target and session links to orders are valid paths."""
    target = protect("SELECT t.channel, COUNT(*) AS n FROM lab.v_campaign_targets t "
                     "JOIN lab.v_orders o ON o.campaign_target_id = t.id GROUP BY t.channel")
    assert target.ok, target.reason
    assert "COUNT(DISTINCT t.customer_id) >= 5" in target.sql and "COUNT(DISTINCT o.customer_id) >= 5" in target.sql
    session = protect("SELECT s.store_id, COUNT(*) AS n FROM lab.v_app_sessions s "
                      "LEFT JOIN lab.v_orders o ON s.order_id = o.id GROUP BY s.store_id")
    assert session.ok, session.reason
    assert "COUNT(DISTINCT s.customer_id) >= 5" in session.sql and "COUNT(DISTINCT o.customer_id) >= 5" in session.sql
    paid = protect("SELECT t.channel, SUM(p.amount) AS sales FROM lab.v_campaign_targets t "
                   "JOIN lab.v_orders o ON o.campaign_target_id = t.id "
                   "JOIN lab.v_payments p ON p.order_id = o.id GROUP BY t.channel")
    assert paid.ok, paid.reason
    # Other id pairs stay closed, and the ids remain unusable as results or filters.
    assert not protect("SELECT t.channel, COUNT(*) FROM lab.v_campaign_targets t "
                       "JOIN lab.v_orders o ON o.id = t.id GROUP BY t.channel").ok
    assert not protect("SELECT s.channel, COUNT(*) FROM lab.v_app_sessions s "
                       "JOIN lab.v_payments p ON p.order_id = s.order_id GROUP BY s.channel").ok
    assert not protect("SELECT o.campaign_target_id, COUNT(*) FROM lab.v_orders o "
                       "JOIN lab.v_campaign_targets t ON o.campaign_target_id = t.id "
                       "GROUP BY o.campaign_target_id").ok


def test_answer_and_empty_result_require_evidence():
    result = {"columns": ["store", "sales"], "rows": [["A", 300], ["B", 100]]}
    assert not rule_judge(result, "A sales are 100, B sales are 300.")[0]
    task = {"question": "sales", "compare": "set", "expect": {}}
    rec = {"answer": "A sales are 100, B sales are 300.", "result": result, "held": []}
    assert not grade_result(task, rec, result)[0]
    task["expect"] = {"no_data": True}
    rec = {"answer": "데이터 없음", "result": None}
    assert not grade_result(task, rec, {"columns": ["x"], "rows": [[1]]})[0]


def test_large_numbers_keep_precision():
    assert not same_result({"rows": [[9007199254740992]]}, {"rows": [[9007199254740993]]})
    assert jsonable(9007199254740993) == "9007199254740993"
    assert jsonable(Decimal("12.34")) == "12.34"


def test_demo_does_not_drop_requested_period():
    svc = SqlAgentService(MemoryStore(), FakeDb(), load_settings({}))
    session = svc.create("지난달 점포별 매출", "demo")
    session = svc.step(session["id"], session["version"])
    assert session["status"] == "needs_input"
    assert session["pending"][0]["name"] == "ask_user" and not session["results"]
    session = svc.answer(session["id"], session["pending"][0]["call_id"], text="지난달로 계속", version=session["version"])
    session = svc.step(session["id"], session["version"])
    assert session["status"] == "needs_input" and not session["results"]


def test_duplicate_approval_does_not_execute_twice():
    entered, release = threading.Event(), threading.Event()

    class SlowDb(FakeDb):
        def __init__(self):
            super().__init__()
            self.read_count = 0

        def run_readonly(self, sql, **kwargs):
            self.read_count += 1
            entered.set()
            assert release.wait(5)
            return dict(self.result)

    db, store = SlowDb(), MemoryStore()
    model = ScriptedModel([call("run_sql", sql="SELECT name FROM lab.v_stores", purpose="test")], model="gpt-4.1-mini")
    settings = load_settings({"OPENAI_API_KEY": "offline-fake"})
    svc = SqlAgentService(store, db, settings, live_client=FakeClient(model))
    session = svc.create("store names", "live")
    session = svc.step(session["id"], session["version"])
    pending = session["pending"][0]
    args = (session["id"], pending["call_id"], True, None, session["version"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(svc.approve, *args)
        try:
            assert entered.wait(5)
            with pytest.raises(Conflict):
                svc.approve(*args)
        finally:
            release.set()
        first.result(timeout=5)
    assert db.read_count == 1 and len(store.audits) == 1 and len(store.results) == 1


def test_legacy_sessions_do_not_expose_old_results():
    db, store = FakeDb(), MemoryStore()
    state = AgentState.new("old session")
    state.policy_version = 0
    state.answer = "sensitive result"
    state.results.append(store.save_result(state.id, "SELECT customer_id FROM lab.v_orders",
                                           ["customer_id"], [[123]], False))
    store.create_session(state, "demo")
    svc = SqlAgentService(store, db, load_settings({}))
    view = svc.view(state.id)
    assert view["status"] == "stopped" and view["results"] == [] and view["trace"] == []
    assert "sensitive result" not in str(view)


def test_saved_query_cannot_claim_verification():
    settings, store, db = load_settings({}), MemoryStore(), FakeDb()
    store.save_query("old", "q", "SELECT name FROM lab.v_stores", verified=True)
    client = TestClient(create_app(settings=settings, db=db, sql=SqlAgentService(store, db, settings)))
    assert client.get("/lab/sql/saved").json()["saved"][0]["verified"] is False
    response = client.post("/lab/sql/saved", json={"title": "new", "question": "q",
                                                    "sql": "SELECT name FROM lab.v_stores", "verified": True})
    assert response.status_code == 201 and response.json()["verified"] is False


def test_large_result_is_rejected_before_storage():
    class Cursor:
        description = [type("Column", (), {"name": "value"})()]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, *_):
            pass

        def fetchmany(self, _):
            return [("x" * (65 * 1024),)]

    class Connection:
        def cursor(self, **_):
            return Cursor()

    @contextmanager
    def reader(_):
        yield Connection()

    db = Database.__new__(Database)
    db._reader = reader
    with pytest.raises(SqlError, match="크기 제한"):
        db.run_readonly("SELECT name FROM lab.v_stores")
