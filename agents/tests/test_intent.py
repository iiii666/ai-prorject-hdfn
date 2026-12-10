"""Question-to-SQL checks must not treat missing filters as a correct answer."""
import pytest

from agents.config import load_settings
from agents.eval.grade import grade_result
from agents.harness.fake_model import FakeClient, ScriptedModel, call, text, SALES_SQL
from agents.intent import check_intent
from agents.sql_agent import SqlAgentService, verify_answer
from agents.store import MemoryStore
from agents.harness.session import AgentState
from agents.privacy import protect
from fakes import FakeDb


QUESTION = "2025년 판교점 오프라인 매출"
CORRECT = ("SELECT s.name, SUM(p.amount) FROM lab.v_orders o "
           "JOIN lab.v_payments p ON p.order_id=o.id JOIN lab.v_stores s ON s.id=o.store_id "
           "WHERE o.status='completed' AND o.ordered_at >= '2025-01-01' "
           "AND o.ordered_at < '2026-01-01' AND o.channel='오프라인' AND s.name='판교점' "
           "GROUP BY s.name")


def reasons(result):
    return {c["condition"] for c in result["checks"] if c["status"] == "review"}


def test_explicit_period_store_channel_are_checked_separately():
    assert check_intent(QUESTION, CORRECT)["status"] == "matched"
    r = check_intent(QUESTION, SALES_SQL)
    assert r["status"] == "review" and reasons(r) == {"기간", "점포", "채널"}
    assert reasons(check_intent(QUESTION, CORRECT.replace("o.channel='오프라인'", "o.channel='모바일 앱'"))) == {"채널"}
    assert reasons(check_intent(QUESTION, CORRECT.replace("s.name='판교점'", "s.name='압구정본점'"))) == {"점포"}


@pytest.mark.parametrize("sql", [
    CORRECT.replace("o.ordered_at < '2026-01-01'", "o.ordered_at < '2025-12-31'"),
    CORRECT.replace("o.ordered_at < '2026-01-01'", "(o.ordered_at < '2026-01-01' OR TRUE)"),
    CORRECT.replace("o.ordered_at", "p.paid_at"),
    CORRECT.replace("JOIN lab.v_stores s ON s.id=o.store_id", "JOIN lab.v_stores s ON TRUE"),
    CORRECT.replace("o.channel='오프라인'", "o.channel='오프라인' AND o.channel='모바일 앱'"),
    CORRECT.replace("o.ordered_at < '2026-01-01'", "o.ordered_at < '2026-01-01' AND o.ordered_at LIKE '2024%'"),
])
def test_bad_or_unproven_predicates_require_review(sql):
    assert check_intent(QUESTION, sql)["status"] == "review"


def test_multiple_scopes_relative_period_and_unsupported_forms_are_not_verified():
    assert check_intent("지난달 매출", CORRECT)["status"] == "review"
    assert check_intent("5월 매출", CORRECT)["status"] == "review"
    assert check_intent("2025년 매출", "SELECT * FROM (" + CORRECT + ") q")["status"] == "review"
    assert check_intent("2025년 매출", "WITH q AS (" + CORRECT + ") SELECT * FROM q "
                        "UNION ALL SELECT * FROM q")["status"] == "review"
    assert check_intent("2025년 매출", CORRECT.replace("2025-01-01", "2024-01-01"))["status"] == "review"
    assert check_intent("2025년 1월부터 3월까지 매출", CORRECT)["status"] == "review"
    assert check_intent("2025년을 제외한 매출", CORRECT)["status"] == "review"
    assert check_intent("판교점 제외 매출", CORRECT)["status"] == "review"
    assert check_intent("오프라인 제외 매출", CORRECT)["status"] == "review"
    assert check_intent("온라인 매출", CORRECT)["status"] == "review"
    assert check_intent("오프라인이 아닌 매출", CORRECT)["status"] == "review"
    assert check_intent("판교점 및 다른 점포 매출", CORRECT)["status"] == "review"
    assert check_intent("2025가 아닌 매출", CORRECT)["status"] == "review"


def test_followup_replaces_only_the_changed_condition():
    question = "2024년 판교점 오프라인 매출"
    assert check_intent(question, CORRECT, ["2025년으로 변경"])["status"] == "matched"
    assert check_intent(question, SALES_SQL, ["전체 기간", "모든 점포", "전체 채널"])["status"] == "matched"
    assert reasons(check_intent(question, CORRECT, ["모바일 앱으로 변경"])) == {"기간", "채널"}


def test_revenue_definition_requires_completed_order_and_payment_join():
    assert check_intent("점포별 매출", SALES_SQL)["status"] == "matched"
    assert reasons(check_intent("점포별 매출", SALES_SQL.replace("o.status = 'completed'", "TRUE"))) == {"매출 정의"}
    assert reasons(check_intent("점포별 매출", SALES_SQL.replace("p.order_id = o.id", "TRUE"))) == {"매출 정의"}
    assert reasons(check_intent("점포별 매출", SALES_SQL.replace("SUM(p.amount)", "COUNT(*)"))) == {"매출 정의"}
    assert reasons(check_intent("점포별 매출", SALES_SQL.replace("SUM(p.amount)", "SUM(p.amount)*0"))) == {"매출 정의"}
    assert reasons(check_intent("점포별 매출", SALES_SQL.replace("s.id = o.store_id", "TRUE"))) == {"매출 정의"}
    unrelated = CORRECT.replace("JOIN lab.v_stores s", "JOIN lab.v_orders other ON TRUE JOIN lab.v_stores s")
    unrelated = unrelated.replace("o.channel='오프라인'", "other.channel='오프라인'")
    assert check_intent(QUESTION, unrelated)["status"] == "review"


def test_interactive_approval_and_final_answer_surface_missing_conditions():
    db, store = FakeDb(), MemoryStore()
    model = ScriptedModel([call("run_sql", sql=SALES_SQL, purpose="매출"), text("매출은 1,523,400,000원입니다.")],
                          model="gpt-4.1-mini")
    settings = load_settings({"OPENAI_API_KEY": "offline-fake"})
    service = SqlAgentService(store, db, settings, live_client=FakeClient(model))
    s = service.create(QUESTION, "live")
    s = service.step(s["id"], s["version"])
    pending = s["pending"][0]
    assert pending["check"]["intent_check"]["status"] == "review"
    s = service.approve(s["id"], pending["call_id"], True, version=s["version"])
    assert s["results"][0]["intent_check"]["status"] == "review"
    s = service.step(s["id"], s["version"])
    assert "조건" in s["answer"] and "1,523" not in s["answer"]
    assert "확인" in s["answer_warning"]


def test_edited_approval_is_checked_again_using_executed_sql():
    db = FakeDb(result={"columns": ["store", "sales"], "rows": [["판교점", 10]], "truncated": False, "ms": 1})
    model = ScriptedModel([call("run_sql", sql=SALES_SQL, purpose="매출"), text("판교점 매출은 10원입니다.")],
                          model="gpt-4.1-mini")
    service = SqlAgentService(MemoryStore(), db, load_settings({"OPENAI_API_KEY": "offline-fake"}),
                              live_client=FakeClient(model))
    s = service.create(QUESTION, "live")
    s = service.step(s["id"], s["version"])
    pending = s["pending"][0]
    assert pending["check"]["intent_check"]["status"] == "review"
    s = service.approve(s["id"], pending["call_id"], True, sql=CORRECT, version=s["version"])
    assert s["results"][0]["intent_check"]["status"] == "matched"
    s = service.step(s["id"], s["version"])
    assert "10" in s["answer"] and not s["answer_warning"]


def test_followup_answer_is_used_in_approval_and_final_check():
    db = FakeDb(result={"columns": ["store", "sales"], "rows": [["판교점", 10]], "truncated": False, "ms": 1})
    model = ScriptedModel([call("ask_user", question="연도는?", options=["2025년으로 변경"]),
                           call("run_sql", sql=CORRECT, purpose="매출"), text("판교점 매출은 10원입니다.")],
                          model="gpt-4.1-mini")
    service = SqlAgentService(MemoryStore(), db, load_settings({"OPENAI_API_KEY": "offline-fake"}),
                              live_client=FakeClient(model))
    s = service.create("2024년 판교점 오프라인 매출", "live")
    s = service.step(s["id"], s["version"])
    s = service.answer(s["id"], s["pending"][0]["call_id"], option="2025년으로 변경", version=s["version"])
    s = service.step(s["id"], s["version"])
    pending = s["pending"][0]
    assert pending["check"]["intent_check"]["status"] == "matched"
    s = service.approve(s["id"], pending["call_id"], True, version=s["version"])
    s = service.step(s["id"], s["version"])
    assert "10" in s["answer"] and not s["answer_warning"]


def test_evaluation_does_not_pass_unverified_question_even_if_rows_match():
    task = {"question": QUESTION, "compare": "set", "expect": {}}
    result = {"columns": ["store", "sales"], "rows": [["판교점", 10]], "truncated": False}
    rec = {"answer": "판교점 매출은 10원", "result": result, "held": [],
           "intent_check": check_intent(QUESTION, SALES_SQL)}
    assert not grade_result(task, rec, result)[0]


def test_opening_old_session_rechecks_the_answer():
    db, store = FakeDb(), MemoryStore()
    state = AgentState.new(QUESTION)
    state.stop("완료", 0, "매출은 1,523,400,000원입니다.")
    store.create_session(state, "demo")
    state.results.append(store.save_result(state.id, protect(SALES_SQL).sql, ["store", "sales"],
                                           [["판교점", 1523400000]], False))
    store.save_session(state, 0)
    view = SqlAgentService(store, db, load_settings({})).view(state.id)
    assert "조건" in view["answer"] and "1,523" not in view["answer"]
    assert view["results"][0]["intent_check"]["status"] == "review"


def test_non_numeric_claim_without_query_is_withheld():
    state = AgentState.new("매출이 늘었나요?")
    state.stop("완료", 0, "매출이 늘었습니다.")
    verify_answer(state, MemoryStore())
    assert "대조하지 못했습니다" in state.answer


SESSION_SQL = ("SELECT o.channel, COUNT(*) AS n FROM lab.v_app_sessions s JOIN lab.v_orders o ON o.id = s.order_id "
               "WHERE s.session_date >= '2025-03-01' AND s.session_date < '2025-04-01' GROUP BY o.channel")
TARGET_SQL = ("SELECT o.channel, COUNT(*) AS n FROM lab.v_campaign_targets t "
              "JOIN lab.v_orders o ON o.campaign_target_id = t.id "
              "WHERE t.targeted_at >= '2025-03-01' AND t.targeted_at < '2025-04-01' GROUP BY o.channel")


def test_session_and_target_questions_may_anchor_on_their_own_date():
    """R17: foreign-key joins to orders keep the event's own date as the period."""
    assert check_intent("2025년 3월에 주문으로 이어진 앱 세션 수를 주문 채널별로", SESSION_SQL)["status"] == "matched"
    assert check_intent("2025년 3월에 캠페인 대상 지정된 고객의 주문 수를 채널별로", TARGET_SQL)["status"] == "matched"
    by_order = SESSION_SQL.replace("s.session_date", "o.ordered_at")
    assert check_intent("2025년 3월에 주문으로 이어진 앱 세션 수를 주문 채널별로", by_order)["status"] == "matched"
    # Without the event word the order date stays the only anchor, and payment
    # date questions still need paid_at.
    assert reasons(check_intent("2025년 3월 주문 수를 채널별로", SESSION_SQL)) == {"기간"}
    assert reasons(check_intent("2025년 3월 세션의 결제일 기준 주문 수", SESSION_SQL)) == {"기간"}


CAMPAIGN_SALES = ("SELECT c.name, SUM(p.amount) AS sales FROM lab.v_campaign_targets t "
                  "JOIN lab.v_campaigns c ON c.id = t.campaign_id "
                  "JOIN lab.v_orders o ON o.campaign_target_id = t.id JOIN lab.v_payments p ON p.order_id = o.id "
                  "WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' "
                  "GROUP BY c.name")


def test_campaign_attributed_revenue_is_a_checked_revenue_definition():
    """R17: target and campaign joins point each order to one row, so payments are not duplicated."""
    assert check_intent("2025년 3월 캠페인별 매출", CAMPAIGN_SALES)["status"] == "matched"
    # The campaign must hang off the target, and the target off the order.
    loose = CAMPAIGN_SALES.replace("c.id = t.campaign_id", "c.id = o.store_id")
    assert "매출 정의" in reasons(check_intent("2025년 3월 캠페인별 매출", loose))
    by_customer = CAMPAIGN_SALES.replace("o.campaign_target_id = t.id", "o.customer_id = t.customer_id")
    assert "매출 정의" in reasons(check_intent("2025년 3월 캠페인별 매출", by_customer))
    sessions = ("SELECT s.store_id, SUM(p.amount) AS sales FROM lab.v_app_sessions s "
                "JOIN lab.v_orders o ON o.id = s.order_id JOIN lab.v_payments p ON p.order_id = o.id "
                "WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' "
                "GROUP BY s.store_id")
    assert "매출 정의" in reasons(check_intent("2025년 3월 세션 점포별 매출", sessions))


# --- R18: CTE마다 기간을 확인한다 -------------------------------------------------------------
BUDGET_SALES = """WITH b AS (SELECT store_id, SUM(spent) AS spent FROM lab.v_budget_daily
  WHERE date >= '2025-03-01' AND date < '2025-04-01' GROUP BY store_id),
s AS (SELECT o.store_id, SUM(p.amount) AS sales FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id = o.id
  WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY o.store_id)
SELECT st.name, b.spent, s.sales FROM lab.v_stores st JOIN b ON b.store_id = st.id JOIN s ON s.store_id = st.id"""
BUDGET_Q = "2025년 3월 점포별 예산 집행액과 완료 주문 매출을 알려줘"


def test_cte_query_checks_period_in_every_dated_cte():
    assert check_intent(BUDGET_Q, BUDGET_SALES)["status"] == "matched"
    no_budget_period = BUDGET_SALES.replace("WHERE date >= '2025-03-01' AND date < '2025-04-01' ", "")
    assert reasons(check_intent(BUDGET_Q, no_budget_period)) == {"기간"}
    wrong_sales_period = BUDGET_SALES.replace("< '2025-04-01' GROUP BY o.store_id", "< '2025-05-01' GROUP BY o.store_id")
    assert reasons(check_intent(BUDGET_Q, wrong_sales_period)) == {"기간"}
    assert reasons(check_intent(BUDGET_Q, BUDGET_SALES.replace("o.status = 'completed' AND ", ""))) == {"매출 정의"}


TIE_Q = "2025년 3월 완료 주문의 결제 건수가 가장 적은 결제 수단은 뭐야?"
TIE_SQL = """WITH m AS (SELECT p.method, COUNT(*) AS n FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id = o.id
  WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY p.method)
SELECT method, n FROM m WHERE n = (SELECT MIN(n) FROM m)"""


def test_cte_tie_subquery_on_cte_is_checked():
    """동점 1위를 모두 고르는 하위 쿼리가 CTE만 읽으면 기간을 확인한다(rank-tie-003)."""
    assert check_intent(TIE_Q, TIE_SQL)["status"] == "matched"
    no_period = TIE_SQL.replace("AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' ", "")
    assert reasons(check_intent(TIE_Q, no_period)) == {"기간"}
    reads_view = TIE_SQL.replace("(SELECT MIN(n) FROM m)", "(SELECT MIN(amount) FROM lab.v_payments)")
    assert reasons(check_intent(TIE_Q, reads_view)) == {"기간"}
    filtered = TIE_SQL.replace("(SELECT MIN(n) FROM m)", "(SELECT MIN(n) FROM m WHERE n > 0)")
    assert reasons(check_intent(TIE_Q, filtered)) == {"기간"}


TOP_CHANNEL_Q = "2025년 3월 모바일 앱 채널에서 완료 주문 매출이 가장 큰 회원 등급은?"
TOP_CHANNEL = """WITH t AS (SELECT c.grade, SUM(p.amount) AS sales FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id = o.id
  JOIN lab.v_customers c ON c.id = o.customer_id WHERE o.status = 'completed' AND o.channel = '모바일 앱'
  AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY c.grade)
SELECT grade, sales FROM t WHERE sales = (SELECT MAX(sales) FROM t)"""


def test_top_wrapper_is_checked_like_its_inner_query():
    """동점 1위 CTE 감싸기는 안쪽 쿼리로 채널·기간·매출 정의를 확인한다(rank-top1-006, rank-tie-002)."""
    assert check_intent(TOP_CHANNEL_Q, TOP_CHANNEL)["status"] == "matched"
    assert reasons(check_intent(TOP_CHANNEL_Q, TOP_CHANNEL.replace("AND o.channel = '모바일 앱'", ""))) == {"채널"}
    # 바깥이 1위 값이 아닌 다른 조건으로 거르면 감싸기로 보지 않는다
    other = TOP_CHANNEL.replace("sales = (SELECT MAX(sales) FROM t)", "sales > 0")
    assert check_intent(TOP_CHANNEL_Q, other)["status"] == "review"
    q = "2024년에 가입한 고객이 가장 많은 주 이용 점포는 어디야?"
    sql = """WITH t AS (SELECT s.name, COUNT(*) AS n FROM lab.v_customers c JOIN lab.v_stores s ON s.id = c.home_store_id
      WHERE c.joined_at >= '2024-01-01' AND c.joined_at < '2025-01-01' GROUP BY s.name)
    SELECT name, n FROM t WHERE n = (SELECT MAX(n) FROM t)"""
    assert check_intent(q, sql)["status"] == "matched"
    assert check_intent(q, sql.replace("'2025-01-01'", "'2025-02-01'"))["status"] == "review"


def test_period_in_left_join_on_is_checked():
    """날짜 조건을 LEFT JOIN ON에 건 경우도 기간을 확인한다(rank-tie-001)."""
    q = "2025년 2월 캠페인 대상 지정 건수가 가장 적은 점포는 어디야?"
    sql = """SELECT s.name, COUNT(ct.campaign_id) AS n FROM lab.v_stores s LEFT JOIN lab.v_campaign_targets ct
      ON ct.store_id = s.id AND ct.targeted_at >= '2025-02-01' AND ct.targeted_at < '2025-03-01' GROUP BY s.name"""
    assert check_intent(q, sql)["status"] == "matched"
    assert check_intent(q, sql.replace("'2025-03-01'", "'2025-04-01'"))["status"] == "review"


def test_cte_query_leaves_store_and_channel_conditions_for_review():
    q = "2025년 3월 판교점 예산 집행액과 완료 주문 매출을 알려줘"
    sql = BUDGET_SALES + " WHERE st.name = '판교점'"
    assert reasons(check_intent(q, sql)) == {"점포"}


ORDERS_2026 = ("SELECT s.name, COUNT(DISTINCT o.customer_id) FROM lab.v_orders o JOIN lab.v_stores s ON s.id=o.store_id "
               "WHERE o.ordered_at >= '2026-01-01' AND o.ordered_at < '2027-01-01' GROUP BY s.name")


@pytest.mark.parametrize("question", ["26년 고객 수", "'26년 고객 수", "26년도 고객 수", "26 년 고객 수", "2026년 고객 수"])
def test_two_digit_year_reads_as_that_year(question):
    """"26년"은 2026년이다. 두 자리 연도를 못 읽어 올바른 SQL까지 '확인 필요'가 되던 문제(G5e)."""
    assert check_intent(question, ORDERS_2026)["status"] == "matched"


def test_two_digit_year_still_catches_a_wrong_period_or_store():
    wrong_year = ORDERS_2026.replace("2026-01-01", "2025-01-01").replace("2027-01-01", "2026-01-01")
    assert check_intent("26년 고객 수", wrong_year)["status"] == "review"
    wrong_store = ORDERS_2026.replace("WHERE", "WHERE s.name='판교점' AND")
    assert reasons(check_intent("26년 압구정본점 고객 수", wrong_store)) >= {"점포"}


def test_durations_are_not_read_as_years():
    """"25년간", "30년 이상"은 햇수다. 연도로 바꾸지 않는다."""
    from agents.intent import normalize_years
    assert normalize_years("25년간 고객 추이") == "25년간 고객 추이"
    assert normalize_years("30년 이상 거래한 고객") == "30년 이상 거래한 고객"
    assert normalize_years("26년 3월과 '25년도") == "2026년 3월과 2025년"
    assert normalize_years("2026년 고객") == "2026년 고객"


@pytest.mark.parametrize("question", ["올 한 해 고객 수", "올 한해 고객 수", "이번 분기 고객 수", "연초부터 고객 수"])
def test_relative_period_wording_is_flagged_not_skipped(question):
    """기간으로 읽지 못해 아예 검사하지 않던 표현은, 최소한 '확인 필요'로 표시한다."""
    assert check_intent(question, ORDERS_2026)["status"] == "review"


def _orders(store=None, channel=None):
    w = ["o.ordered_at >= '2026-01-01'", "o.ordered_at < '2027-01-01'"]
    if store:
        w.insert(0, f"s.name = '{store}'")
    if channel:
        w.append(f"o.channel = '{channel}'")
    return ("SELECT s.name, COUNT(DISTINCT o.customer_id) FROM lab.v_orders o JOIN lab.v_stores s ON s.id=o.store_id "
            "WHERE " + " AND ".join(w) + " GROUP BY s.name")


@pytest.mark.parametrize("question,store", [
    ("2026년 압구정 고객 수", "압구정본점"), ("2026년 압구정 매장 고객 수", "압구정본점"),
    ("2026년 본점 고객 수", "압구정본점"), ("2026년 압구정과 본점 고객 수", "압구정본점"),
    ("2026년 판교 고객 수", "판교점"), ("2026년 더현대 고객 수", "더현대 서울"), ("2026년 더현대서울 고객 수", "더현대 서울"),
])
def test_store_nicknames_are_checked_against_the_store_filter(question, store):
    """점포 약칭도 점포 조건으로 확인한다. 다른 점포의 SQL이면 통과시키지 않는다."""
    assert check_intent(question, _orders(store))["status"] == "matched"
    other = "판교점" if store != "판교점" else "압구정본점"
    r = check_intent(question, _orders(other))
    assert r["status"] == "review" and "점포" in reasons(r)


@pytest.mark.parametrize("question,channel,wrong", [
    ("2026년 압구정본점 매장 구매 고객 수", "오프라인", "모바일 앱"),
    ("2026년 압구정본점 매장에서 주문한 고객 수", "오프라인", "모바일 앱"),
    ("2026년 압구정본점 앱 주문 고객 수", "모바일 앱", "오프라인"),
    ("2026년 압구정본점 앱에서 구매한 고객 수", "모바일 앱", "오프라인"),
])
def test_channel_synonyms_are_checked_against_the_channel_filter(question, channel, wrong):
    assert check_intent(question, _orders("압구정본점", channel))["status"] == "matched"
    r = check_intent(question, _orders("압구정본점", wrong))
    assert r["status"] == "review" and "채널" in reasons(r)


def test_store_words_that_are_not_channels_stay_unchecked():
    """"매장별", "압구정 매장"은 점포 이야기다. 채널 조건으로 읽지 않는다."""
    assert "채널" not in {c["condition"] for c in check_intent("2026년 매장별 고객 수", _orders())["checks"]}
    assert "채널" not in {c["condition"] for c in check_intent("2026년 압구정 매장 고객 수", _orders("압구정본점"))["checks"]}


REVENUE_SQL = ("SELECT SUM(p.amount) FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id=o.id "
               "JOIN lab.v_stores s ON s.id=o.store_id WHERE s.name='압구정본점' {extra} "
               "AND o.ordered_at >= '2026-01-01' AND o.ordered_at < '2027-01-01'")


@pytest.mark.parametrize("word", ["매출", "판매액", "판매 금액 합계"])
def test_revenue_synonyms_need_the_revenue_definition(word):
    good = REVENUE_SQL.format(extra="AND o.status='completed'")
    bad = REVENUE_SQL.format(extra="AND o.status='cancelled'")
    assert check_intent(f"2026년 압구정본점 {word}", good)["status"] == "matched"
    r = check_intent(f"2026년 압구정본점 {word}", bad)
    assert r["status"] == "review" and "매출 정의" in reasons(r)


def test_budget_actual_wording_is_not_read_as_revenue():
    """"실적"은 예산·실적 표를 가리킬 수 있어 매출 정의로 보지 않는다."""
    r = check_intent("2026년 압구정본점 실적", REVENUE_SQL.format(extra="AND o.status='cancelled'"))
    assert "매출 정의" not in {c["condition"] for c in r["checks"]}


def test_payment_amount_by_method_is_not_the_revenue_definition():
    """"결제 수단별 결제 금액"은 결제 표 자체를 묻는다. 완료 주문 조건을 요구하지 않는다(골든 agg-005)."""
    sql = "SELECT p.method, SUM(p.amount) FROM lab.v_payments p JOIN lab.v_orders o ON o.id=p.order_id GROUP BY p.method"
    assert check_intent("결제 수단별 결제 금액 합계를 알려줘", sql)["status"] == "not_checked"


RATIO_Q = "2025년 3월 점포별로 완료 주문 중 모바일 앱 주문이 차지하는 비율을 알려줘"
RATIO_SQL = ("SELECT s.name, COUNT(*) FILTER (WHERE o.channel='모바일 앱') * 100.0 / COUNT(*) FROM lab.v_orders o "
             "JOIN lab.v_stores s ON s.id=o.store_id WHERE o.status='completed' "
             "AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY s.name")


def test_ratio_question_accepts_channel_inside_filter_or_case():
    assert check_intent(RATIO_Q, RATIO_SQL)["status"] == "matched"
    case_sql = RATIO_SQL.replace("COUNT(*) FILTER (WHERE o.channel='모바일 앱')",
                                 "SUM(CASE WHEN o.channel='모바일 앱' THEN 1 ELSE 0 END)")
    assert check_intent(RATIO_Q, case_sql)["status"] == "matched"


def test_ratio_channel_inside_filter_must_be_the_requested_one():
    wrong = RATIO_SQL.replace("'모바일 앱'", "'오프라인'")
    assert reasons(check_intent(RATIO_Q, wrong)) == {"채널"}
    assert reasons(check_intent(RATIO_Q, RATIO_SQL.replace("o.channel='모바일 앱'", "o.channel<>'모바일 앱'"))) == {"채널"}


def test_non_ratio_question_still_needs_a_where_channel_condition():
    question = "2025년 3월 점포별 모바일 앱 완료 주문 건수를 알려줘"
    assert reasons(check_intent(question, RATIO_SQL)) == {"채널"}


def test_filter_channel_does_not_override_a_conflicting_where_channel():
    conflicting = RATIO_SQL.replace("WHERE o.status='completed'", "WHERE o.status='completed' AND o.channel='오프라인'")
    assert reasons(check_intent(RATIO_Q, conflicting)) == {"채널"}
