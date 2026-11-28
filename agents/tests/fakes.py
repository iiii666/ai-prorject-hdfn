"""DB 없이 도구·서비스를 시험하는 가짜 DB. 실행한 SQL을 모두 기록한다."""
from agents.db import SqlError
from agents.sqlguard import ALLOWED_VIEWS

COLUMNS = {
    "v_stores": [("id", "bigint"), ("name", "character varying")],
    "v_orders": [("id", "bigint"), ("customer_id", "bigint"), ("store_id", "bigint"),
                 ("channel", "character varying"), ("ordered_at", "character varying"),
                 ("status", "character varying"), ("campaign_target_id", "bigint")],
    "v_payments": [("id", "bigint"), ("order_id", "bigint"), ("amount", "bigint"),
                   ("method", "character varying"), ("paid_at", "character varying")],
    "v_customers": [("id", "bigint"), ("grade", "character varying"), ("joined_at", "character varying"),
                    ("home_store_id", "bigint")],
}
STORE_SALES = {"columns": ["store", "sales"],
               "rows": [["더현대 서울", 1523400000], ["압구정본점", 1310050000], ["판교점", 990000000]],
               "truncated": False, "ms": 12}


class FakeDb:
    def __init__(self, result=None, fail=None):
        self.executed, self.result, self.fail = [], result or STORE_SALES, fail

    def ping(self):
        return True

    def lab_views(self):
        return sorted(ALLOWED_VIEWS)

    def lab_columns(self, view):
        return [{"name": n, "type": t} for n, t in COLUMNS.get(view, [("id", "bigint")])]

    def asset_descriptions(self):
        return {"orders": "주문 원장 (취소 포함)", "stores": "점포 기준정보"}

    def run_readonly(self, sql, limit=500, timeout_ms=5000, wrap=True, params=None):
        self.executed.append(sql)
        if self.fail:
            raise SqlError(self.fail)
        low = sql.lower()
        if "count(*)" in low and "union all" in low:   # list_tables 행 수
            import re
            return {"columns": ["v", "n"], "rows": [[v, 3] for v in re.findall(r"select '(v_\w+)'", low)],
                    "truncated": False, "ms": 1}
        if "count(*)" in low and "group by" not in low:
            return {"columns": ["n"], "rows": [[3]], "truncated": False, "ms": 1}
        if "group by 1 order by 2 desc limit" in low:   # describe_table 대표값
            return {"columns": ["v", "n"], "rows": [["completed", 90], ["cancelled", 10]],
                    "truncated": False, "ms": 1}
        if "min(" in low and "max(" in low:
            return {"columns": ["lo", "hi"], "rows": [["2024-01-01", "2026-11-13"]], "truncated": False, "ms": 1}
        if "ilike" in low:
            return {"columns": ["v"], "rows": [["압구정본점"]], "truncated": False, "ms": 1}
        return dict(self.result)

    def explain(self, sql, timeout_ms=5000):
        self.executed.append("EXPLAIN " + sql)
        if self.fail:
            raise SqlError(self.fail)
        return {"total_cost": 1234.5, "plan_rows": 3, "node": "Aggregate"}
