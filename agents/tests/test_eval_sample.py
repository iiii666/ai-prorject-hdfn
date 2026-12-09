"""The evaluation sample must not read or affect production customer data."""
import pytest

from agents.db import SqlError
from agents.eval.runner import load_taskset
from agents.eval.sample import COLUMNS, SAMPLE_VERSION, SampleDatabase, SampleLedger, sample_sql
from agents.sqlguard import ALLOWED_VIEWS


def test_sample_rewrites_only_allowed_views_and_keeps_parameters():
    sql = sample_sql("SELECT name FROM lab.v_stores WHERE name ILIKE %s")
    assert "__eval_sample_v_stores" in sql and "lab.v_stores" not in sql
    assert sql.count("%") == 1 and "%s" in sql
    assert set(COLUMNS) == ALLOWED_VIEWS


@pytest.mark.parametrize("sql", [
    "SELECT name FROM public.customers",
    "SELECT rolname FROM pg_roles",
    "SELECT 1; SELECT name FROM public.customers",
    "WITH __eval_sample_v_customers AS (SELECT 1) SELECT * FROM __eval_sample_v_customers",
    "SELECT pg_read_file('/etc/passwd')",
])
def test_sample_fails_closed_for_unsafe_sources(sql):
    with pytest.raises(SqlError):
        sample_sql(sql)


def test_sample_supports_all_current_gold_queries():
    for task in load_taskset("sql_v1"):
        if task["gold_sql"]:
            assert "WITH __eval_sample_v_stores" in sample_sql(task["gold_sql"]), task["id"]


def test_sample_adapter_rewrites_both_execution_and_explain_without_fallback():
    class Snapshot:
        def __init__(self):
            self.calls = []

        def run_readonly(self, sql, **kwargs):
            self.calls.append(sql)
            return {"columns": [], "rows": [], "truncated": False}

        def explain(self, sql, **kwargs):
            self.calls.append(sql)
            return {"total_cost": 1, "plan_rows": 1}

    snapshot = Snapshot()
    sample = SampleDatabase(snapshot)
    query = "WITH q AS (SELECT name FROM lab.v_stores) SELECT * FROM q"
    sample.run_readonly(query)
    sample.explain(query)
    assert len(snapshot.calls) == 2
    assert all("lab.v_stores" not in sql and "__eval_sample_v_stores" in sql for sql in snapshot.calls)
    with pytest.raises(SqlError):
        sample.run_readonly("SELECT name FROM public.customers")
    assert len(snapshot.calls) == 2


def test_sample_ledger_does_not_read_persistent_privacy_records():
    ledger = SampleLedger()
    first = ledger.privacy_reserve("a", ["customer-aggregate"], 3600)
    ledger.privacy_complete(first["id"], {"rows": [[5]]})
    assert not ledger.privacy_reserve("b", ["customer-aggregate"], 3600)["cached"]
    assert SAMPLE_VERSION.startswith("synthetic-")


@pytest.mark.pg
def test_sample_runs_on_postgresql_without_reading_or_writing_customer_ledger(pg):
    import uuid
    from agents.config import PRICES
    from agents.auth import Principal, set_principal, reset_principal
    from agents.eval.runner import evaluate
    from agents.store import PgStore, PrivacyLimit
    owner = "test-sample-" + uuid.uuid4().hex
    token = set_principal(Principal(owner, "admin"))
    ledger = PgStore(pg)
    before = pg.query("SELECT count(*) FROM lab_privacy_queries")[0][0]
    reservation = None
    try:
        reservation = ledger.privacy_reserve(uuid.uuid4().hex, ["customer-aggregate"], 3600)
        with pg.evaluation_snapshot() as snapshot:
            db = SampleDatabase(snapshot)
            with db._snapshot._reader(5000) as connection:
                assert connection.execute("SHOW search_path").fetchone()[0] == "pg_catalog"
            rows = db.run_readonly("SELECT name FROM lab.v_products ORDER BY id")
            assert [r[0] for r in rows["rows"]] == ["샘플 의류", "샘플 식품", "샘플 가구"]
            assert db.run_readonly("SELECT name FROM lab.v_stores WHERE name ILIKE %s", params=("%판교%",))["rows"] == [["판교점"]]
        tasks = [t for t in load_taskset("sql_v1") if t["id"] in ("agg-001", "agg-002")]
        result = evaluate(tasks, pg, "demo", prices=PRICES)
        assert len(result["rows"]) == 2 and result["summary"]["dataset"] == SAMPLE_VERSION
        assert pg.query("SELECT count(*) FROM lab_privacy_queries")[0][0] == before + 1
        with pytest.raises(PrivacyLimit):
            ledger.privacy_reserve(uuid.uuid4().hex, ["customer-aggregate"], 3600)
    finally:
        if reservation:
            pg.execute("DELETE FROM lab_privacy_queries WHERE id=%s AND owner_id=%s", (reservation["id"], owner))
        reset_principal(token)


@pytest.mark.pg
def test_sample_gold_has_single_ranking_winner_and_empty_no_data(pg):
    """순위 문항은 1위가 하나여야 한다. 균등 분포면 3자 동점이 되어 LIMIT 1이 임의 행을 고른다."""
    from agents.eval.grade import top_group
    with pg.evaluation_snapshot() as snapshot:
        db = SampleDatabase(snapshot)
        for t in load_taskset("sql_v1"):
            if not t["gold_sql"]:
                continue
            rows = db.run_readonly(t["gold_sql"], limit=500, timeout_ms=15000)["rows"]
            if t["expect"]["no_data"]:
                assert rows == [], t["id"]
                continue
            assert rows, t["id"]
            if t["compare"] == "top1":
                assert "limit" not in t["gold_sql"].lower(), t["id"]
                assert len(top_group({"rows": rows})) == 1, (t["id"], rows)
