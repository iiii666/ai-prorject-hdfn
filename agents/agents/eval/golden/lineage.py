"""데이터 리니지의 지표 정의(마트 뷰)를 합성 샘플 위에서 재현한다(설계 §3.1, R8). 검사기 전용이다.

운영 DB의 `dw_fact_orders` 같은 마트 뷰는 에이전트 허용 목록(lab.v_*)에 없다. 검사기는 같은 정의를
lab.v_* 위의 CTE로 앞에 붙여 실행한다. CTE 이름은 쿼리 안에서 정의되므로 sqlguard와 샘플 격리를
그대로 통과하고, 에이전트 SQL에는 이 정의가 붙지 않으므로 에이전트는 여전히 마트 이름을 쓸 수 없다.

정의는 server/schema.sql의 뷰를 옮긴 것이다. 고객 이름처럼 lab 뷰에 없는 컬럼은 뺐다.
"""
import sqlglot
from sqlglot import exp

from ..sample import METADATA

MARTS = {
    "dw_fact_orders": (
        "SELECT o.id, o.customer_id, o.store_id, o.channel, o.ordered_at, o.status, o.campaign_target_id,"
        " p.amount, p.method FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id = o.id"
        " WHERE o.status = 'completed'"),
    "mart_sales_daily": (
        "SELECT ordered_at AS date, store_id, channel, SUM(amount) AS sales, COUNT(*) AS orders,"
        " COUNT(DISTINCT customer_id) AS customers FROM dw_fact_orders GROUP BY ordered_at, store_id, channel"),
    "mart_customer_ltv": (
        "SELECT c.id AS customer_id, c.grade, COUNT(f.id) AS orders, COALESCE(SUM(f.amount), 0) AS lifetime_value,"
        " MIN(f.ordered_at) AS first_purchase, MAX(f.ordered_at) AS last_purchase"
        " FROM lab.v_customers c LEFT JOIN dw_fact_orders f ON f.customer_id = c.id GROUP BY c.id, c.grade"),
    "report_sales": (
        "SELECT m.date, m.store_id, m.channel, m.sales, m.orders, m.customers, s.name AS store_name"
        " FROM mart_sales_daily m JOIN lab.v_stores s ON s.id = m.store_id"),
    "report_customers": "SELECT * FROM mart_customer_ltv",
}
# 정의 순서대로 붙여야 뒤의 CTE가 앞의 CTE를 참조할 수 있다.
ORDER = ("dw_fact_orders", "mart_sales_daily", "mart_customer_ltv", "report_sales", "report_customers")
ASSETS = {a["id"]: a for a in METADATA["assets"]}


def upstream(asset: str) -> list[str]:
    """asset이 기대는 원천 테이블(SOURCE)을 리니지 간선으로 거슬러 찾는다."""
    parents = {}
    for a, b in METADATA["edges"]:
        parents.setdefault(b, []).append(a)
    seen, stack, out = set(), [asset], set()
    while stack:
        cur = stack.pop()
        for p in parents.get(cur, []):
            if p in seen:
                continue
            seen.add(p)
            (out.add(p) if ASSETS.get(p, {}).get("type") == "SOURCE" else stack.append(p))
    return sorted(out)


def with_marts(sql: str) -> str:
    """sql이 쓰는 마트 이름의 정의(와 그 정의가 기대는 마트)를 WITH 절 앞에 붙인다.
    파싱하지 못하면 sql을 그대로 돌려준다. 실행 단계에서 SqlError로 그 문항만 걸린다."""
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return sql
    own = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used = {t.name.lower() for t in tree.find_all(exp.Table) if not t.db} - own
    need, changed = set(), True
    need |= used & set(MARTS)
    while changed:
        changed = False
        for name in list(need):
            deps = {t.name.lower() for t in sqlglot.parse_one(MARTS[name], read="postgres").find_all(exp.Table)
                    if not t.db} & set(MARTS)
            if not deps <= need:
                need |= deps
                changed = True
    if not need:
        return sql
    ctes = [exp.CTE(this=sqlglot.parse_one(MARTS[n], read="postgres"), alias=exp.TableAlias(this=exp.to_identifier(n)))
            for n in ORDER if n in need]
    existing = tree.args.get("with_")
    if existing:
        existing.set("expressions", ctes + existing.expressions)
    else:
        tree.set("with_", exp.With(expressions=ctes))
    return tree.sql(dialect="postgres")
