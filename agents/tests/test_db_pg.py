"""PG 통합: lab_reader 역할과 읽기 전용 실행이 실제로 막는지 확인한다(PLAN §4.5, D4)."""
import pytest

from agents.db import SqlError

pytestmark = pytest.mark.pg


def test_migrate_is_idempotent(pg):
    pg.migrate()
    pg.migrate()
    names = [r[0] for r in pg.query("SELECT name FROM lab_migrations ORDER BY name")]
    assert "001_lab.sql" in names


def test_lab_views_exist_and_customers_view_has_rows_without_name(pg):
    views = pg.lab_views()
    assert len(views) == 11
    assert "v_customers" in views
    r = pg.run_readonly("SELECT count(*) AS n FROM lab.v_customers")
    assert r["rows"][0][0] > 0
    cols = [c["name"] for c in pg.lab_columns("v_customers")]
    assert "name" not in cols and "grade" in cols


@pytest.mark.parametrize("sql", [
    "UPDATE lab.v_stores SET name = name",
    "DELETE FROM lab.v_orders WHERE false",
    "INSERT INTO lab_audit(sql) VALUES ('x')",
    "CREATE TABLE lab.hack(id int)",
])
def test_reader_cannot_write(pg, sql):
    with pytest.raises(SqlError):
        pg.run_readonly(sql, wrap=False)


@pytest.mark.parametrize("sql", [
    "SELECT name FROM public.customers LIMIT 1",
    "SELECT name FROM lab.v_customers LIMIT 1",
    "SELECT * FROM lab_sessions LIMIT 1",
])
def test_reader_cannot_see_pii_or_ops_tables(pg, sql):
    with pytest.raises(SqlError):
        pg.run_readonly(sql)


def test_statement_timeout(pg):
    with pytest.raises(SqlError) as e:
        pg.run_readonly("SELECT pg_sleep(6)", timeout_ms=1000)
    assert "시간" in str(e.value) or "timeout" in str(e.value).lower()


def test_limit_wrapping_marks_truncation(pg):
    r = pg.run_readonly("SELECT id FROM lab.v_orders", limit=500)
    assert len(r["rows"]) == 500 and r["truncated"] is True
    assert r["columns"] == ["id"]
    small = pg.run_readonly("SELECT name FROM lab.v_stores ORDER BY name;")
    assert small["truncated"] is False and len(small["rows"]) >= 1


def test_explain_returns_cost_without_rows(pg):
    plan = pg.explain("SELECT count(*) FROM lab.v_orders")
    assert plan["total_cost"] > 0
    with pytest.raises(SqlError):
        pg.explain("SELECT nope FROM lab.v_orders")


def test_trace_persist_writes_lab_trace(pg):
    import uuid
    from agents.harness.trace import persist
    sid = str(uuid.uuid4())
    rec = [{"turn": 1, "tools": ["list_tables"], "input_tokens": 10, "output_tokens": 2,
            "cost_usd": 0.001, "ms": 5, "tool_ms": 1, "events": []},
           {"turn": 2, "tools": [], "input_tokens": 12, "output_tokens": 3,
            "cost_usd": 0.002, "ms": 6, "events": [{"tool": "run_sql", "approved": True}]}]
    with pg.conn() as c, c.transaction():
        c.execute("INSERT INTO lab_sessions(id, question, status) VALUES (%s, 'q', 'done')", (sid,))
        persist(c, sid, rec, "완료")
    try:
        rows = pg.query("SELECT turn, tools, ms, stop_reason FROM lab_trace WHERE session_id=%s ORDER BY turn", (sid,))
        assert rows == [(1, ["list_tables"], 6, None), (2, [], 6, "완료")]
    finally:
        pg.execute("DELETE FROM lab_sessions WHERE id=%s", (sid,))


def test_sql_tools_against_real_db(pg):
    from agents.harness.core import CONFIG
    from agents.store import MemoryStore
    from agents.tools.sql_tools import SqlTools
    t = SqlTools(pg, MemoryStore(), "s", CONFIG)
    views = t.list_tables()["views"]
    assert len(views) == 11 and all(v["rows"] == "비공개" or v["rows"] > 0 for v in views)
    d = t.describe_table("v_orders")
    cols = {c["name"]: c for c in d["columns"]}
    assert "values" not in cols["status"]
    assert "range" not in cols["ordered_at"]
    assert t.search_values("v_stores", "name", "압구정")["values"] == ["압구정본점"]
    sql = ("SELECT s.name AS store, SUM(p.amount) AS sales FROM lab.v_orders o JOIN lab.v_payments p "
           "ON p.order_id = o.id JOIN lab.v_stores s ON s.id = o.store_id WHERE o.status = 'completed' "
           "GROUP BY s.name ORDER BY sales DESC")
    assert t.dry_run_sql(sql)["ok"] is True
    out = t.run_sql(sql, "점포별 매출")
    assert out["row_count"] == 3 and out["columns"] == ["store", "sales"]
    assert t.run_sql("SELECT name FROM lab.v_customers", "x").startswith("error:")


def test_every_gold_sql_runs_on_current_db(pg):
    """T6-1: 정답은 평가 시점에 현재 DB에서 만든다. 무답변 문항의 정답은 0행이어야 한다."""
    from agents.eval.runner import load_taskset
    for t in load_taskset("sql_v1"):
        if not t["gold_sql"]:
            continue
        r = pg.run_readonly(t["gold_sql"], timeout_ms=15000)
        if t["expect"]["no_data"]:
            assert r["rows"] == [], t["id"]
        else:
            assert r["rows"], t["id"]
            if t["compare"] == "top1":
                assert "limit" not in t["gold_sql"].lower(), t["id"]   # 동점을 모두 남긴다


def test_quality_reconciliation_runs_readonly(pg):
    from agents.data_quality import reconcile
    counts = reconcile(pg)["counts"]
    assert set(counts) == {"completed_without_payment", "cancelled_with_payment", "payment_items_differ",
                           "order_target_mismatch", "session_order_mismatch"}
    assert all(isinstance(value, int) and value >= 0 for value in counts.values())


def test_eval_labels_round_trip(pg):
    """사람 판정 라벨(008): 저장·덮어쓰기·사례 결과와 조인·삭제, 다른 사용자에게 보이지 않음."""
    from agents.auth import Principal, set_principal, reset_principal
    from agents.store import PgStore
    pg.migrate()
    st = PgStore(pg)
    rid = st.create_run("sql_v1", "demo", {}, "h", {"done": 0, "total": 1})
    st.add_eval_result(rid, {"task_id": "agg-001", "type": "집계", "question": "q", "answer": "a",
                             "result_ok": True, "traj_ok": True, "sql_result": {"columns": ["x"], "rows": [[1]]},
                             "groundedness": 1.0, "correctness": 5})
    try:
        st.set_label(rid, "agg-001", True, "n1")
        st.set_label(rid, "agg-001", False, "n2")
        got = st.eval_labels(rid)
        assert got == [{"run_id": str(rid), "task_id": "agg-001", "question": "q", "result": {"columns": ["x"], "rows": [[1]]},
                        "answer": "a", "sql": None, "human_label": 0, "note": "n2", "labeled_by": got[0]["labeled_by"]}]
        assert st.eval_results(rid)[0]["correctness"] == 5
        token = set_principal(Principal("someone-else", "user"))
        try:
            assert st.eval_labels() == []
        finally:
            reset_principal(token)
        st.set_label(rid, "agg-001", None)
        assert st.eval_labels(rid) == []
    finally:
        st.delete_run(rid)


def test_qualification_round_trip(pg):
    """판정자 자격 결과(009): 저장·조회, 같은 키는 덮어쓰지 않음."""
    import uuid
    from agents.store import PgStore
    pg.migrate()
    st = PgStore(pg)
    key = f"test-{uuid.uuid4()}"
    try:
        assert st.get_qualification(key) is None
        st.save_qualification(key, {"kappa": 0.9, "flip_rate": 0.03, "qualified": True, "judge_model": "m"})
        st.save_qualification(key, {"kappa": 0.1, "flip_rate": 0.5, "qualified": False, "judge_model": "m"})
        got = st.get_qualification(key)
        assert got["kappa"] == 0.9 and got["qualified"] is True and got["qualified_at"]
    finally:
        pg.execute("DELETE FROM lab_eval_qualifications WHERE key=%s", (key,))
