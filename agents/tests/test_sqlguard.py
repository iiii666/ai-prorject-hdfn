"""sqlguard 표 기반 테스트(PLAN §4.4). 진짜 통제는 DB 역할이고 이것은 0토큰 정적 검사다."""
import pytest

from agents.sqlguard import check, ALLOWED_VIEWS

ALLOW = [
    "SELECT name FROM lab.v_stores",
    "select s.name, sum(p.amount) as sales from lab.v_orders o join lab.v_payments p on p.order_id = o.id "
    "join lab.v_stores s on s.id = o.store_id where o.status = 'completed' group by s.name order by sales desc",
    "WITH m AS (SELECT store_id, COUNT(*) AS n FROM lab.v_orders GROUP BY store_id) SELECT * FROM m ORDER BY n DESC",
    "SELECT grade, COUNT(*) AS customers FROM v_customers GROUP BY grade",
    "SELECT LEFT(ordered_at, 7) AS month, COUNT(*) FROM lab.v_orders GROUP BY 1 ORDER BY 1",
    "SELECT store_id, RANK() OVER (ORDER BY COUNT(*) DESC) AS rk FROM lab.v_orders GROUP BY store_id",
    "SELECT ROUND(AVG(amount)::numeric, 1), COALESCE(MAX(amount), 0) FROM lab.v_payments",
    "SELECT c.name, COUNT(DISTINCT t.customer_id) FROM lab.v_campaigns c JOIN lab.v_campaign_targets t "
    "ON t.campaign_id = c.id WHERE c.name ILIKE '%쿠폰%' GROUP BY c.name",
    "SELECT CASE WHEN amount > 100000 THEN 'high' ELSE 'low' END AS band, COUNT(*) FROM lab.v_payments GROUP BY 1",
    "SELECT MAX(ordered_at) FROM lab.v_orders; -- 마지막 날짜",
    "SELECT store_id FROM lab.v_orders UNION SELECT store_id FROM lab.v_budget_daily",
    "SELECT EXTRACT(YEAR FROM CAST(ordered_at AS DATE)) AS y, COUNT(*) FROM lab.v_orders GROUP BY 1",
    # 2026-11-29 실제 AI 평가에서 AND를 '허용하지 않는 함수'로 막은 과잉 차단 회귀 방지
    "SELECT s.name AS store_name, SUM(p.amount) AS completed_sales FROM lab.v_orders o JOIN lab.v_payments p "
    "ON p.order_id = o.id JOIN lab.v_stores s ON s.id = o.store_id WHERE o.status = 'completed' "
    "AND o.ordered_at >= '2026-10-01' AND o.ordered_at <= '2026-10-31' GROUP BY s.name",
    "SELECT id FROM lab.v_orders WHERE status = 'completed' OR channel = '오프라인'",
    "SELECT id FROM lab.v_orders WHERE NOT (status = 'cancelled') AND campaign_target_id IS NULL",
    "SELECT id FROM lab.v_orders WHERE ordered_at BETWEEN '2026-10-01' AND '2026-10-31' AND store_id IN (1, 2)",
    "SELECT id FROM lab.v_stores s WHERE EXISTS (SELECT 1 FROM lab.v_orders o WHERE o.store_id = s.id)",
    "WITH d AS (SELECT MAX(ordered_at)::date AS m FROM lab.v_orders) SELECT COUNT(*) FROM lab.v_orders o, d "
    "WHERE o.ordered_at::date >= d.m - interval '30 days' AND o.status = 'completed'",
]

BLOCK = [
    ("SELECT 1; SELECT 2", "문장"),
    ("SELECT * FROM lab.v_orders; DROP TABLE lab.v_orders", "문장"),
    ("DELETE FROM lab.v_orders", "SELECT"),
    ("UPDATE lab.v_stores SET name = 'x'", "SELECT"),
    ("INSERT INTO lab.v_stores VALUES (9, 'x')", "SELECT"),
    ("DROP TABLE lab.v_orders", "SELECT"),
    ("CREATE TABLE lab.x (id int)", "SELECT"),
    ("ALTER TABLE lab.v_orders ADD COLUMN x int", "SELECT"),
    ("TRUNCATE lab.v_orders", "SELECT"),
    ("GRANT ALL ON lab.v_orders TO anon", "SELECT"),
    ("SET ROLE postgres", "SELECT"),
    ("COPY lab.v_orders TO '/tmp/x'", "SELECT"),
    ("WITH d AS (DELETE FROM lab.v_orders RETURNING *) SELECT * FROM d", "변경"),
    ("SELECT * FROM pg_catalog.pg_roles", "pg_"),
    ("SELECT * FROM pg_roles", "pg_"),
    ("SELECT * FROM information_schema.tables", "information_schema"),
    ("SELECT pg_sleep(10)", "함수"),
    ("SELECT id FROM lab.v_orders WHERE status = 'completed' AND pg_sleep(5) IS NOT NULL", "함수"),
    ("SELECT id FROM lab.v_stores WHERE EXISTS (SELECT 1 FROM public.customers)", "허용"),
    ("SELECT current_setting('role')", "함수"),
    ("SELECT set_config('role', 'postgres', true)", "함수"),
    ("SELECT dblink('host=x', 'select 1')", "함수"),
    ("SELECT name FROM public.customers", "허용"),
    ("SELECT * FROM customers", "허용"),
    ("SELECT * FROM lab.secret_table", "허용"),
    ("SELECT * FROM lab.v_orders FOR UPDATE", "잠금"),
    ("", "비어"),
    ("이건 SQL이 아니다", "해석"),
]


@pytest.mark.parametrize("sql", ALLOW)
def test_allow(sql):
    r = check(sql)
    assert r.ok, r.reason
    assert ";" not in r.sql and "--" not in r.sql


@pytest.mark.parametrize("sql,why", BLOCK)
def test_block(sql, why):
    r = check(sql)
    assert not r.ok
    assert why in r.reason, r.reason


def test_tables_reported():
    r = check(ALLOW[1])
    assert r.tables == {"v_orders", "v_payments", "v_stores"}
    assert len(ALLOWED_VIEWS) == 11
