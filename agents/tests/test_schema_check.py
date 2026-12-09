"""원격 스키마 점검(agents.schema_check)과 PG 테스트의 원격 차단."""
import pytest

from agents import schema_check as S
from agents.db import MIGRATIONS
from agents.eval.sample import COLUMNS


class FakeConn:
    """information_schema·lab_migrations·DISTINCT 조회에만 답하는 가짜 연결. 쓰기 SQL이 오면 실패한다."""

    def __init__(self, columns=None, values=None, migrations=None, read_only="on"):
        self.columns = columns if columns is not None else {v: list(c) for v, c in COLUMNS.items()}
        self.values = values or {k: set(v["sample"]) for k, v in S.EXPECTED_VALUES.items()}
        self.migrations = migrations if migrations is not None else [f.name for f in MIGRATIONS.glob("*.sql")]
        self.read_only, self.sql = read_only, []

    def execute(self, sql, params=None):
        self.sql.append(sql)
        low = sql.lower()
        assert not any(w in low for w in ("insert", "update ", "delete", "create", "alter", "drop")), sql
        if low.startswith("show transaction_read_only"):
            rows = [(self.read_only,)]
        elif "to_regclass" in low:
            rows = [("lab_migrations",)]
        elif "from lab_migrations" in low:
            rows = [(m,) for m in self.migrations]
        elif "information_schema.columns" in low:
            rows = list(self.columns.get(params[0], []))
            if "data_type" not in low:
                rows = [(c,) for c, _ in rows]
        elif low.startswith("select distinct"):
            view = sql.split('lab."')[1].split('"')[0]
            col = sql.split('"')[1]
            rows = [(v,) for v in self.values.get((view, col), set())]
        else:
            rows = []
        return Result(rows)

    def commit(self):
        pass

    def rollback(self):
        pass


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


def test_matching_schema_is_ok():
    report = S.check(FakeConn())
    assert report["ok"] and not report["errors"] and not report["warnings"]


def test_reports_missing_columns_types_values_and_migrations():
    columns = {v: list(c) for v, c in COLUMNS.items()}
    columns["v_orders"] = [c for c in columns["v_orders"] if c[0] != "status"]
    columns["v_payments"] = [("id", "bigint"), ("order_id", "bigint"), ("amount", "text"),
                             ("method", "text"), ("paid_at", "date")]
    del columns["v_budget_daily"]
    values = {k: set(v["sample"]) for k, v in S.EXPECTED_VALUES.items()}
    values[("v_orders", "channel")] = {"오프라인", "온라인몰"}
    migrations = [f.name for f in MIGRATIONS.glob("*.sql")][:-1] + ["999_unknown.sql"]
    report = S.check(FakeConn(columns=columns, values=values, migrations=migrations))
    text = "\n".join(report["errors"] + report["warnings"])
    assert not report["ok"]
    assert "lab.v_orders: 코드가 쓰는 컬럼이 원격에 없다: status" in text
    assert "lab.v_payments.amount: 타입이 다르다" in text
    assert "paid_at" not in text  # date는 샘플의 text 날짜와 같게 동작한다
    assert "lab.v_budget_daily 뷰가 원격에 없다" in text
    assert "모바일 앱" in text and "온라인몰" in text
    assert "999_unknown.sql" in text and "아직 적용되지 않은 마이그레이션" in text


def test_required_value_missing_is_an_error():
    values = {k: set(v["sample"]) for k, v in S.EXPECTED_VALUES.items()}
    values[("v_orders", "status")] = {"done", "cancelled"}
    report = S.check(FakeConn(values=values))
    assert any("completed" in e for e in report["errors"])


def test_refuses_to_query_unless_the_session_is_read_only():
    conn = FakeConn(read_only="off")
    with pytest.raises(RuntimeError, match="읽기 전용"):
        S._read_only(conn)
    assert not any("information_schema" in s or "lab_migrations" in s for s in conn.sql)


def test_pg_fixture_skips_remote_hosts(monkeypatch):
    import conftest
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db.example.supabase.co:5432/postgres")
    for key in ("DB_HOST", "DB_SSL", "DB_SSL_CA"):
        monkeypatch.delenv(key, raising=False)
    assert conftest._has_db() and conftest._db_host() not in conftest.LOCAL_HOSTS
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres@127.0.0.1:55499/postgres")
    assert conftest._db_host() in conftest.LOCAL_HOSTS


def test_known_remote_only_values_are_info_not_warnings():
    values = {k: set(v["sample"]) for k, v in S.EXPECTED_VALUES.items()}
    values[("v_products", "category")] |= {"뷰티", "가전"}
    report = S.check(FakeConn(values=values))
    assert report["info"]["v_products.category.remote_only"] == ["뷰티"]
    assert [w for w in report["warnings"] if "category" in w] == [
        "lab.v_products.category: 평가 샘플에 없는 원격 값: 가전"]


def test_expected_sample_values_are_the_sample_fixture_values():
    from agents.eval.sample import FIXTURE
    for (view, col), want in S.EXPECTED_VALUES.items():
        for value in want["sample"]:
            assert f"'{value}'" in FIXTURE, (view, col, value)
        for value in want.get("remote_only", ()):
            assert f"'{value}'" not in FIXTURE, (view, col, value)
