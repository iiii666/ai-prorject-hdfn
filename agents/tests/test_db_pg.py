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
