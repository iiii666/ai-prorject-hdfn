"""FILTER·CASE 조건부 집계는 허용하되, 조건으로 나뉘는 두 쪽 모두 고객 0명 또는 5명 이상이어야 그룹을 낸다."""
import pytest

from agents.privacy import protect, without_threshold

CANCEL_RATE = ("SELECT s.name, COUNT(*) FILTER (WHERE o.status='cancelled') AS c, COUNT(*) AS t "
               "FROM lab.v_orders o JOIN lab.v_stores s ON s.id=o.store_id GROUP BY s.name")


def test_filter_aggregate_gets_group_and_both_side_cohort_guards():
    r = protect(CANCEL_RATE)
    assert r.ok and r.applied and r.changed, r.reason
    assert r.sql.count("COUNT(DISTINCT o.customer_id)") == 5   # 그룹 기준 1 + 조건 쪽 2 + 반대쪽 2
    assert "NOT (COALESCE(o.status = 'cancelled', FALSE))" in r.sql


def test_case_aggregate_is_guarded_like_filter():
    r = protect("SELECT SUM(CASE WHEN status='cancelled' THEN 1 ELSE 0 END) FROM lab.v_orders")
    assert r.ok and "FILTER(WHERE status = 'cancelled')" in r.sql


def test_guarded_sql_is_stable_when_protected_again():
    first = protect(CANCEL_RATE)
    again = protect(first.sql)
    assert again.ok and again.sql == first.sql and not again.changed


def test_model_cannot_pre_write_a_weaker_guard():
    weak = CANCEL_RATE + " HAVING COUNT(DISTINCT o.customer_id) >= 5 OR TRUE"
    r = protect(weak)
    assert r.ok and r.changed and r.sql.count("COUNT(DISTINCT o.customer_id)") >= 5


def test_threshold_stripping_for_empty_check_removes_cohort_guards_too():
    stripped = without_threshold(protect(CANCEL_RATE).sql)
    assert stripped and "HAVING" not in stripped


@pytest.mark.parametrize("sql", [
    # 식별자로 한 명을 골라내는 조건
    "SELECT c.grade, SUM(o.id) FILTER (WHERE c.id = 3) FROM lab.v_customers c "
    "JOIN lab.v_orders o ON o.customer_id=c.id GROUP BY c.grade",
    "SELECT grade, SUM(CASE WHEN id = 3 THEN 1 ELSE 0 END) FROM lab.v_customers GROUP BY grade",
    # 조건을 CASE·FILTER 밖에서 불리언으로 우회
    "SELECT grade, SUM((grade='VIP')::int) FROM lab.v_customers GROUP BY grade",
    # 서브쿼리·함수가 섞인 조건이나 집계식
    "SELECT grade, SUM(CASE WHEN (SELECT 1)=1 THEN 1 END) FROM lab.v_customers GROUP BY grade",
    "SELECT grade, COUNT(*) FILTER (WHERE EXTRACT(DOW FROM joined_at) = 1) FROM lab.v_customers GROUP BY grade",
    "SELECT grade, SUM(CASE WHEN grade IN (SELECT grade FROM lab.v_customers) THEN 1 END) "
    "FROM lab.v_customers GROUP BY grade",
    # 윈도 함수는 계속 금지
    "SELECT grade, COUNT(*), SUM(COUNT(*)) OVER () FROM lab.v_customers GROUP BY grade",
])
def test_unsafe_conditional_forms_stay_blocked(sql):
    assert not protect(sql).ok
