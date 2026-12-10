"""Deterministic, generated evaluation data that never reads application tables.

Each query is checked against the normal allowlist and its physical lab views
are replaced by private CTEs made solely from constants and generate_series.
The database is used only as a SQL engine; no sample tables are persisted.
"""
import hashlib
import json
import uuid
from contextlib import contextmanager
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from ..db import Database, SqlError
from ..sqlguard import ALLOWED_VIEWS, check

PREFIX = "__eval_sample_"

# These relations are entirely synthetic, generated locally in the SQL query.
# Group sizes are deliberately skewed (1:2:3 stores, 3:2:2 products, 2:3:1 campaigns,
# 4:3:2:1 grades) so ranking and per-group questions have distinct values instead of ties.
# Coverage (golden design §3.1): cancellations in both channels, three payment methods,
# three departments, campaigns ending on different dates (all covering the Jan-Mar spend
# and targeting dates), dates spread over days (joins in 2024, targeting Jan-Mar 2025, sessions on
# the same day as their linked order), orders linked to a campaign target at rates that
# differ by campaign (A 1/6, B 1/3, C 2/3 of a targeted customer's orders, only between the
# targeting date and the campaign end), app sessions linked to the same customer's order on the
# same day, store and channel at rates that differ by store (3/5, 1/5, 4/15), and customers
# 241-260 with no orders or sessions.
# Payment methods and budget departments use the remote seed's names (server/fixtures/db.mjs) so the
# agent learns the real category values; only the names were renamed 1:1, every number is unchanged.
# The remote's fourth product category (뷰티) is deliberately absent (golden design §3.1).
FIXTURE = """
WITH
__eval_sample_v_stores(id,name) AS (VALUES (1,'더현대 서울'),(2,'압구정본점'),(3,'판교점')),
__eval_sample_v_products(id,name,category,price) AS (VALUES
  (1,'샘플 의류','패션',10000),(2,'샘플 식품','식품',12000),(3,'샘플 가구','리빙',14000)),
__eval_sample_v_customers AS (
  SELECT g::bigint AS id, CASE WHEN g-(g/10)*10 < 4 THEN '일반' WHEN g-(g/10)*10 < 7 THEN '실버'
    WHEN g-(g/10)*10 < 9 THEN '골드' ELSE 'VIP' END AS grade,
    TO_CHAR(DATE '2024-01-01' + ((g-1)-((g-1)/366)*366), 'YYYY-MM-DD') AS joined_at,
    (g-(g/3)*3+1)::bigint AS home_store_id FROM generate_series(1,260) AS g),
__eval_sample_v_orders AS (
  SELECT g::bigint AS id, c::bigint AS customer_id,
    (CASE g-(g/6)*6 WHEN 0 THEN 1 WHEN 1 THEN 2 WHEN 2 THEN 2 ELSE 3 END)::bigint AS store_id,
    CASE WHEN g-(g/2)*2=0 THEN '모바일 앱' ELSE '오프라인' END AS channel,
    TO_CHAR(DATE '2025-01-01' + d, 'YYYY-MM-DD') AS ordered_at,
    CASE WHEN g-(g/11)*11=0 THEN 'cancelled' ELSE 'completed' END AS status,
    CASE WHEN d >= (c-1)-((c-1)/90)*90 AND (
        (c-(c/6)*6 IN (3,4) AND k=0)
     OR (c-(c/6)*6 IN (0,1,2) AND k<2 AND d<=180)
     OR (c-(c/6)*6=5 AND k<4 AND d<=89)) THEN c::bigint END AS campaign_target_id
  FROM (SELECT g, (g-1)-((g-1)/240)*240+1 AS c, (g-1)/240 AS k, (g-1)-((g-1)/365)*365 AS d
        FROM generate_series(1,1440) AS g) AS x),
__eval_sample_v_payments AS (
  SELECT id, id AS order_id, (10000+(id-(id/5)*5)*2000)::bigint AS amount,
    CASE id-(id/4)*4 WHEN 2 THEN '간편결제' WHEN 3 THEN '현대백화점 상품권' ELSE '신용카드' END AS method,
    ordered_at AS paid_at FROM __eval_sample_v_orders WHERE status='completed'),
__eval_sample_v_order_items AS (
  SELECT id, id AS order_id, (CASE id-(id/7)*7 WHEN 0 THEN 1 WHEN 1 THEN 1 WHEN 2 THEN 1
    WHEN 3 THEN 2 WHEN 4 THEN 2 ELSE 3 END)::bigint AS product_id, 1::bigint AS quantity,
    (10000+(id-(id/5)*5)*2000)::bigint AS unit_price FROM __eval_sample_v_orders),
__eval_sample_v_campaigns(id,name,channel,start_date,end_date) AS (VALUES
  (1,'샘플 캠페인 A','오프라인','2025-01-01','2025-12-31'),
  (2,'샘플 캠페인 B','모바일 앱','2025-01-01','2025-06-30'),
  (3,'샘플 캠페인 C','오프라인','2025-01-01','2025-03-31')),
__eval_sample_v_campaign_targets AS (
  SELECT id, (CASE id-(id/6)*6 WHEN 0 THEN 2 WHEN 1 THEN 2 WHEN 2 THEN 2
    WHEN 3 THEN 1 WHEN 4 THEN 1 ELSE 3 END)::bigint AS campaign_id, id AS customer_id,
    home_store_id AS store_id, CASE WHEN id-(id/2)*2=0 THEN '모바일 앱' ELSE '오프라인' END AS channel,
    TO_CHAR(DATE '2025-01-01' + ((id-1)-((id-1)/90)*90)::int, 'YYYY-MM-DD') AS targeted_at FROM __eval_sample_v_customers),
__eval_sample_v_app_sessions AS (
  SELECT g::bigint AS id, ((g-1)-((g-1)/240)*240+1)::bigint AS customer_id,
    (CASE g-(g/6)*6 WHEN 0 THEN 1 WHEN 1 THEN 2 WHEN 2 THEN 2 ELSE 3 END)::bigint AS store_id,
    '모바일 앱'::text AS channel, TO_CHAR(DATE '2025-01-01' + ((g-1)-((g-1)/365)*365)::int, 'YYYY-MM-DD') AS session_date,
    (60+(g-(g/7)*7)*30+CASE WHEN linked THEN 120 ELSE 0 END)::bigint AS duration_seconds,
    1::bigint AS viewed_product, (CASE WHEN linked OR g-(g/5)*5=0 THEN 1 ELSE 0 END)::bigint AS added_cart,
    CASE WHEN linked THEN g END::bigint AS order_id
  FROM (SELECT g, g-(g/30)*30 IN (0,6,12,2,8,4,10,16,22) AS linked FROM generate_series(1,1440) AS g) AS x),
__eval_sample_v_budget_daily AS (
  SELECT TO_CHAR(DATE '2025-01-01'+(g-(g/90)*90),'YYYY-MM-DD') AS date,
    (CASE g-(g/6)*6 WHEN 0 THEN 1 WHEN 1 THEN 2 WHEN 2 THEN 2 ELSE 3 END)::bigint AS store_id,
    CASE WHEN g-(g/2)*2=0 THEN '모바일 앱' ELSE '오프라인' END AS channel,
    CASE g-(g/5)*5 WHEN 0 THEN '디지털 마케팅' WHEN 1 THEN '디지털 마케팅' WHEN 2 THEN 'CRM 캠페인' WHEN 3 THEN 'CRM 캠페인' ELSE '점포 프로모션' END AS department,
    (100000+(g-(g/5)*5)*10000)::bigint AS planned, (70000+(g-(g/7)*7)*5000)::bigint AS spent,
    120000::bigint AS sales_target FROM generate_series(1,270) AS g),
__eval_sample_v_campaign_spend AS (
  SELECT (store_id-(store_id/3)*3+1)::bigint AS campaign_id, store_id, channel, date, planned, spent
  FROM __eval_sample_v_budget_daily)
SELECT 1
"""

COLUMNS = {
    "v_stores": [("id", "bigint"), ("name", "text")],
    "v_products": [("id", "bigint"), ("name", "text"), ("category", "text"), ("price", "bigint")],
    "v_customers": [("id", "bigint"), ("grade", "text"), ("joined_at", "text"), ("home_store_id", "bigint")],
    "v_orders": [("id", "bigint"), ("customer_id", "bigint"), ("store_id", "bigint"), ("channel", "text"),
                 ("ordered_at", "text"), ("status", "text"), ("campaign_target_id", "bigint")],
    "v_payments": [("id", "bigint"), ("order_id", "bigint"), ("amount", "bigint"), ("method", "text"), ("paid_at", "text")],
    "v_order_items": [("id", "bigint"), ("order_id", "bigint"), ("product_id", "bigint"),
                      ("quantity", "bigint"), ("unit_price", "bigint")],
    "v_campaigns": [("id", "bigint"), ("name", "text"), ("channel", "text"), ("start_date", "text"), ("end_date", "text")],
    "v_campaign_targets": [("id", "bigint"), ("campaign_id", "bigint"), ("customer_id", "bigint"),
                           ("store_id", "bigint"), ("channel", "text"), ("targeted_at", "text")],
    "v_app_sessions": [("id", "bigint"), ("customer_id", "bigint"), ("store_id", "bigint"), ("channel", "text"),
                       ("session_date", "text"), ("duration_seconds", "bigint"), ("viewed_product", "bigint"),
                       ("added_cart", "bigint"), ("order_id", "bigint")],
    "v_budget_daily": [("date", "text"), ("store_id", "bigint"), ("channel", "text"), ("department", "text"),
                       ("planned", "bigint"), ("spent", "bigint"), ("sales_target", "bigint")],
    "v_campaign_spend": [("campaign_id", "bigint"), ("store_id", "bigint"), ("channel", "text"),
                         ("date", "text"), ("planned", "bigint"), ("spent", "bigint")],
}
# Copy of server/fixtures/asset_metadata.json, the lineage metadata the application seeds.
# The agent sees these descriptions in production, so evaluation can use the same context.
METADATA_PATH = Path(__file__).with_name("asset_metadata.json")
METADATA = json.loads(METADATA_PATH.read_text(encoding="utf-8"))
ASSET_DESCRIPTIONS = {a["id"]: a["description"] for a in METADATA["assets"]}
SAMPLE_VERSION = "synthetic-" + hashlib.sha256(
    (FIXTURE + json.dumps(COLUMNS, ensure_ascii=False, sort_keys=True)
     + json.dumps(METADATA, ensure_ascii=False, sort_keys=True)).encode("utf-8")
).hexdigest()[:12]


def sample_sql(sql):
    guarded = check(sql)
    if not guarded.ok:
        raise SqlError("샘플 평가 SQL 검증 실패: " + guarded.reason)
    try:
        tree = sqlglot.parse_one(guarded.sql, read="postgres")
        if any(cte.alias_or_name.lower().startswith(PREFIX) for cte in tree.find_all(exp.CTE)):
            raise ValueError("reserved CTE")
        for scope in traverse_scope(tree):
            for _, (node, source) in scope.selected_sources.items():
                if not isinstance(source, exp.Table):
                    continue
                if not isinstance(node, exp.Table) or source.name not in ALLOWED_VIEWS or source.db not in ("", "lab"):
                    raise ValueError("unsupported source")
                old_name = node.name
                if not node.args.get("alias"):
                    node.set("alias", exp.TableAlias(this=exp.to_identifier(old_name)))
                node.set("this", exp.to_identifier(PREFIX + source.name))
                node.set("db", None)
                node.set("catalog", None)
        fixture = sqlglot.parse_one(FIXTURE, read="postgres").args["with_"]
        existing = tree.args.get("with_")
        if existing:
            existing.set("expressions", [cte.copy() for cte in fixture.expressions] + existing.expressions)
        else:
            tree.set("with_", fixture.copy())
        return tree.sql(dialect="postgres")
    except Exception:
        raise SqlError("샘플 평가의 데이터 격리를 확인할 수 없다") from None


class _CatalogOnlyDatabase(Database):
    """Keep database-defined functions outside the sample execution path."""
    def __init__(self, source):
        self._source = source

    @contextmanager
    def _reader(self, timeout_ms):
        with self._source._reader(timeout_ms) as connection:
            connection.execute("SET LOCAL search_path = pg_catalog")
            yield connection


class SampleDatabase:
    def __init__(self, snapshot, metadata=True):
        self._snapshot = _CatalogOnlyDatabase(snapshot) if isinstance(snapshot, Database) else snapshot
        self.metadata = metadata
        self.cache_identity = uuid.uuid4()

    def run_readonly(self, sql, **kwargs):
        return self._snapshot.run_readonly(sample_sql(sql), **kwargs)

    def explain(self, sql, **kwargs):
        return self._snapshot.explain(sample_sql(sql), **kwargs)

    def lab_views(self):
        return sorted(COLUMNS)

    def lab_columns(self, view):
        return [{"name": name, "type": kind} for name, kind in COLUMNS.get(view, [])]

    def asset_descriptions(self):
        return dict(ASSET_DESCRIPTIONS) if self.metadata else {}


class SampleLedger:
    """Repeat limiting is unnecessary for data generated inside each query."""
    def evaluation_key(self):
        return b"synthetic-evaluation-only"

    def privacy_reserve(self, fingerprint, families, window_seconds, session_id=None):
        return {"id": str(uuid.uuid4()), "cached": False}

    def privacy_complete(self, rid, result):
        pass

    def privacy_fail(self, rid):
        pass
