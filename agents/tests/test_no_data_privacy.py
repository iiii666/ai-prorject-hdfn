"""G5b: 0행 결과에 '공개할 수 있는 고객 수에 미달'을 붙이던 문제.

보호 조건(HAVING COUNT(DISTINCT 고객) >= 5)을 뺀 확인 쿼리로 원본이 비었는지만 보고,
실제로 가려졌을 때만 보호 문구를 쓴다(사용자 결정 A안). 확인 쿼리의 값은 어디에도 남기지 않는다.
"""
from agents.eval.grade import NO_DATA
from agents.harness.core import CONFIG
from agents.harness.session import AgentState
from agents.privacy import protect, without_threshold
from agents.sql_agent import privacy_filtered, verify_answer
from agents.store import MemoryStore
from agents.tools.sql_tools import SqlTools
from fakes import FakeDb

QUESTION = "2024년 점포별 완료 주문 매출 합계를 알려줘"
SQL = ("SELECT s.name AS store, SUM(p.amount) AS sales FROM lab.v_orders o "
       "JOIN lab.v_payments p ON p.order_id = o.id JOIN lab.v_stores s ON s.id = o.store_id "
       "WHERE o.status = 'completed' AND o.ordered_at >= '2024-01-01' AND o.ordered_at < '2025-01-01' "
       "GROUP BY s.name")
EMPTY = {"columns": ["store", "sales"], "rows": [], "truncated": False, "ms": 1}


class SmallGroupDb(FakeDb):
    """보호 조건이 있으면 0행, 없으면 고객 3명짜리 그룹 1행(원본에 데이터가 있지만 가려짐)."""

    def run_readonly(self, sql, limit=500, timeout_ms=5000, wrap=True, params=None):
        self.executed.append(sql)
        if "count(distinct" in sql.lower():
            return dict(EMPTY)
        return {"columns": ["store", "sales"], "rows": [["판교점", 777777]], "truncated": False, "ms": 1}


class BrokenCheckDb(FakeDb):
    def run_readonly(self, sql, limit=500, timeout_ms=5000, wrap=True, params=None):
        if "count(distinct" not in sql.lower():
            raise RuntimeError("check failed")
        return dict(EMPTY)


def run(db, question=QUESTION):
    s = AgentState.new(question)
    store = MemoryStore()
    t = SqlTools(db, store, s.id, CONFIG, events=s.events, question=question)
    out = t.run_sql(SQL, "점포별 매출")
    s.results = t.results
    s.stop("완료", 0, "2024년 점포별 매출은 없습니다.")
    verify_answer(s, store)
    return s, store.get_result(out["result_id"]), out


def test_without_threshold_removes_only_the_privacy_conjunct():
    protected = protect(SQL + " HAVING SUM(p.amount) > 10").sql
    assert "COUNT(DISTINCT o.customer_id) >= 5" in protected
    check = without_threshold(protected)
    assert "COUNT(DISTINCT" not in check and "SUM(p.amount) > 10" in check
    # 모델이 미리 쓴 보호 조건도 같은 조건이다
    own = SQL + " HAVING COUNT(DISTINCT o.customer_id) >= 5"
    assert "HAVING" not in without_threshold(protect(own).sql)
    assert without_threshold("SELECT 1") is None


def test_without_threshold_keeps_ungrouped_aggregates_empty_when_source_is_empty():
    # G5d nod-006·008: GROUP BY 없는 집계는 대상이 없어도 1행(0)을 돌려줘 "가려짐"으로 잘못 봤다
    qty = ("SELECT COALESCE(SUM(oi.quantity), 0) AS q FROM lab.v_orders AS o "
           "JOIN lab.v_order_items AS oi ON oi.order_id = o.id "
           "JOIN lab.v_products AS p ON p.id = oi.product_id WHERE p.category = '전자제품'")
    check = without_threshold(protect(qty).sql)
    assert "COUNT(DISTINCT" not in check and check.endswith("HAVING COUNT(*) > 0")
    own = ("SELECT COUNT(*) AS n FROM lab.v_customers WHERE grade = '다이아몬드' "
           "HAVING COUNT(DISTINCT v_customers.id) >= 5")
    assert without_threshold(own).endswith("HAVING COUNT(*) > 0")
    # 보호가 CTE 안에 있고 바깥이 GROUP BY 없는 집계여도 같다
    cte = ("WITH t AS (SELECT o.store_id, SUM(p.amount) AS a FROM lab.v_orders o "
           "JOIN lab.v_payments p ON p.order_id = o.id GROUP BY o.store_id) SELECT COALESCE(SUM(a), 0) FROM t")
    check = without_threshold(protect(cte).sql)
    assert "COUNT(DISTINCT" not in check and check.endswith("FROM t HAVING COUNT(*) > 0")
    # GROUP BY가 있으면 그룹마다 행이 있으므로 조건을 더하지 않는다
    assert "COUNT(*)" not in without_threshold(protect(SQL).sql)


def test_really_empty_result_says_no_data_without_privacy_sentence():
    s, r, out = run(FakeDb(result=EMPTY))
    assert r["metadata"]["privacy_masked"] is False
    assert s.answer == "조건에 맞는 데이터가 없습니다."
    assert "미달" not in s.answer and "보호" not in s.answer and NO_DATA.search(s.answer)
    assert privacy_filtered(r) is False
    assert "가려진 그룹은 없다" in out["note"]


def test_masked_result_says_below_threshold_and_leaks_no_values():
    s, r, out = run(SmallGroupDb())
    assert r["metadata"]["privacy_masked"] is True
    assert "없" in s.answer and "미달" in s.answer
    assert privacy_filtered(r) is True
    # 확인 쿼리의 값(777777)은 답·도구 출력·저장 결과·이벤트·감사 기록에 없다
    blob = repr((s.answer, s.answer_warning, out, r, s.events))
    assert "777777" not in blob and "판교점" not in s.answer


def test_unknown_check_keeps_ambiguous_sentence():
    s, r, _ = run(BrokenCheckDb())
    assert r["metadata"]["privacy_masked"] is None
    assert s.answer == "조건에 맞는 데이터가 없거나 공개할 수 있는 고객 수에 미달했습니다."
    assert privacy_filtered(r) is True
