"""PostgreSQL 연결. 앱 역할 풀 + lab_reader 읽기 전용 실행(PLAN §4.4 최종 통제)."""
import json
import os
import time
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse, unquote

import psycopg
from psycopg_pool import ConnectionPool

from . import config as _config  # noqa: F401  (루트 .env 로드)

MIGRATIONS = Path(__file__).with_name("migrations")
READER = "lab_reader"


class SqlError(Exception):
    """사용자·모델에게 그대로 보여 줄 수 있는 SQL 오류."""


def conninfo_from_env(env=os.environ) -> str:
    if env.get("DATABASE_URL"):
        u = urlparse(env["DATABASE_URL"])
        host, port = u.hostname, u.port or 5432
        user, password = unquote(u.username or ""), unquote(u.password or "")
        dbname = unquote(u.path.lstrip("/")) or "postgres"
    else:
        host, port = env.get("DB_HOST", "127.0.0.1"), int(env.get("DB_PORT", 5432))
        user, password = env.get("DB_USER", "postgres"), env.get("DB_PASSWORD", "")
        dbname = env.get("DB_DATABASE", "postgres")
    local = host in ("127.0.0.1", "localhost", "::1")
    mode = (env.get("DB_SSL") or ("false" if local else "require")).lower()
    sslmode = "disable" if mode in ("false", "disable") else "require"
    if env.get("DB_SSL_CA"):
        sslmode = f"verify-full sslrootcert={env['DB_SSL_CA']}"
    return psycopg.conninfo.make_conninfo(
        host=host, port=port, user=user, password=password, dbname=dbname
    ) + f" sslmode={sslmode} application_name=agent-lab"


def jsonable(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, (bytes, memoryview)):
        return "<binary>"
    return v


def _message(e: Exception) -> str:
    if isinstance(e, psycopg.errors.QueryCanceled):
        return "실행 시간이 초과되었다(statement_timeout). 조건을 좁히거나 집계를 줄인다"
    diag = getattr(e, "diag", None)
    text = (diag.message_primary if diag and diag.message_primary else str(e)).strip()
    return text.splitlines()[0][:300]


class Database:
    def __init__(self, conninfo: str, max_size: int = 4):
        # Supabase 세션 풀러는 prepared statement를 막지 않지만, 트랜잭션 풀러와 호환되도록 끈다.
        self.pool = ConnectionPool(conninfo, min_size=0, max_size=max_size, open=True,
                                   kwargs={"prepare_threshold": None, "autocommit": False},
                                   timeout=15)

    @classmethod
    def from_env(cls):
        return cls(conninfo_from_env())

    def close(self):
        self.pool.close()

    def ping(self):
        with self.pool.connection() as c:
            c.execute("SELECT 1")
        return True

    def query(self, sql, params=None):
        with self.pool.connection() as c:
            return c.execute(sql, params).fetchall()

    def execute(self, sql, params=None):
        with self.pool.connection() as c:
            c.execute(sql, params)

    @contextmanager
    def conn(self):
        with self.pool.connection() as c:
            yield c

    def migrate(self):
        with self.pool.connection() as c, c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtext('agent-lab-migrate'))")
            c.execute("CREATE TABLE IF NOT EXISTS lab_migrations (name text PRIMARY KEY,"
                      " applied_at timestamptz NOT NULL DEFAULT now())")
            c.execute("ALTER TABLE lab_migrations ENABLE ROW LEVEL SECURITY")
            done = {r[0] for r in c.execute("SELECT name FROM lab_migrations").fetchall()}
            for f in sorted(MIGRATIONS.glob("*.sql")):
                if f.name in done:
                    continue
                c.execute(f.read_text(encoding="utf-8"))
                c.execute("INSERT INTO lab_migrations(name) VALUES (%s)", (f.name,))

    # --- 조회 실행: lab_reader + READ ONLY + statement_timeout ---------------------------
    @contextmanager
    def _reader(self, timeout_ms):
        with self.pool.connection() as c:
            try:
                with c.transaction():
                    # 한 번의 왕복으로 설정한다(원격 DB 지연을 줄인다).
                    c.execute(f"SET TRANSACTION READ ONLY; SET LOCAL statement_timeout = {int(timeout_ms)};"
                              f" SET LOCAL ROLE {READER}; SET LOCAL search_path = lab")
                    yield c
            except psycopg.Error as e:
                raise SqlError(_message(e)) from None

    def run_readonly(self, sql: str, limit: int = 500, timeout_ms: int = 5000, wrap: bool = True,
                     params=None):
        body = sql.strip().rstrip(";").strip()
        text = f"SELECT * FROM ({body}) AS _lab_q LIMIT {int(limit) + 1}" if wrap else body
        t0 = time.perf_counter()
        with self._reader(timeout_ms) as c:
            cur = c.execute(text, params)
            cols = [d.name for d in cur.description] if cur.description else []
            rows = [[jsonable(v) for v in r] for r in cur.fetchall()] if cur.description else []
        truncated = wrap and len(rows) > limit
        return {"columns": cols, "rows": rows[:limit], "truncated": truncated,
                "ms": round((time.perf_counter() - t0) * 1000)}

    def explain(self, sql: str, timeout_ms: int = 5000):
        body = sql.strip().rstrip(";").strip()
        with self._reader(timeout_ms) as c:
            plan = c.execute(f"EXPLAIN (FORMAT JSON) {body}").fetchone()[0]
        if isinstance(plan, str):
            plan = json.loads(plan)
        top = plan[0]["Plan"]
        return {"total_cost": top.get("Total Cost", 0), "plan_rows": top.get("Plan Rows", 0),
                "node": top.get("Node Type")}

    # --- 메타데이터(앱 역할로 조회, 에이전트 SQL에는 허용하지 않는 카탈로그) -------------------
    def lab_views(self) -> list[str]:
        rows = self.query("SELECT table_name FROM information_schema.views"
                          " WHERE table_schema='lab' ORDER BY 1")
        return [r[0] for r in rows]

    def lab_columns(self, view: str) -> list[dict]:
        rows = self.query("SELECT column_name, data_type FROM information_schema.columns"
                          " WHERE table_schema='lab' AND table_name=%s ORDER BY ordinal_position",
                          (view,))
        return [{"name": r[0], "type": r[1]} for r in rows]

    def asset_descriptions(self) -> dict[str, str]:
        try:
            return {r[0]: r[1] for r in self.query("SELECT id, description FROM asset_metadata")}
        except psycopg.Error:
            return {}
