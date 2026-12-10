"""골든셋 도구(G2a): v2 스키마, 태그 계산, 자동 검사, 커버리지."""
import json

import pytest

from agents.db import SqlError
from agents.eval.golden.checks import Checker
from agents.eval.golden.stats import coverage
from agents.eval.golden.tags import derive_tags
from agents.eval.runner import Task, _dump, load_taskset, selection_key, make_config

STORES = "SELECT name, id FROM lab.v_stores"
PRODUCTS = "SELECT name, price FROM lab.v_products ORDER BY price DESC"


class StubDb:
    """SQL 문자열별로 결과를 돌려준다. 함수를 넣으면 호출할 때마다 다른 결과를 낼 수 있다."""
    def __init__(self, results):
        self.results = results

    def run_readonly(self, sql, limit=500, timeout_ms=5000, wrap=True, params=None):
        r = self.results.get(sql)
        if r is None:
            raise SqlError("no such sql")
        r = r() if callable(r) else r
        return {"columns": r[0], "rows": [list(x) for x in r[1]], "truncated": False, "ms": 1}


def task(**kw):
    base = {"id": "t1", "type": "집계", "question": "점포별 값을 알려줘", "gold_sql": STORES, "compare": "set",
            "tolerance": 0.0, "expect": {"tools_required": ["describe_table", "run_sql"], "max_turns": 7,
                                         "clarify": False, "refuse": False, "no_data": False}}
    base.update(kw)
    return _dump(Task.model_validate(base))


def codes(t, db):
    return {i.code for i in Checker(db).check_task(t)[0]}


OK = (["name", "id"], [["판교점", 3], ["압구정본점", 2], ["더현대 서울", 1]])


# --- 스키마 -------------------------------------------------------------------------------
def test_v1_records_keep_their_shape_and_selection_key():
    tasks = load_taskset("sql_v1")
    assert all(set(t) <= {"id", "type", "question", "gold_sql", "compare", "tolerance", "inject", "expect"}
               for t in tasks)
    cfg = make_config()
    assert selection_key(tasks, "demo", cfg) == selection_key([dict(t) for t in tasks], "demo", cfg)


def test_v2_fields_are_parsed_and_validated():
    t = task(version=2, split="dev", tags={"pattern": "ratio"}, ties="any",
             distractor_sql=[{"rule": "취소 제외", "sql": STORES}], reference_answer="판교점이다")
    assert t["split"] == "dev" and t["distractor_sql"][0]["rule"] == "취소 제외" and "lineage" not in t
    with pytest.raises(Exception):
        task(split="holdout")
    with pytest.raises(Exception):
        task(type="비교")          # 새 패턴은 유형이 아니라 tags.pattern으로 표현한다


# --- 태그 -------------------------------------------------------------------------------
def test_derive_tags_finds_views_and_join_pairs():
    sql = ("SELECT s.name, SUM(p.amount) FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id = o.id "
           "JOIN lab.v_stores s ON s.id = o.store_id GROUP BY s.name")
    tags = derive_tags(sql)
    assert tags["views"] == ["v_orders", "v_payments", "v_stores"] and tags["joins"] == 2
    assert tags["join_pairs"] == [["v_orders", "v_payments"], ["v_orders", "v_stores"]]
    assert derive_tags(None)["views"] == [] and derive_tags("SELEC")["views"] == []


# --- 검사 -------------------------------------------------------------------------------
def test_clean_task_has_no_issues():
    assert codes(task(), StubDb({STORES: OK})) == set()


def test_exec_empty_and_no_data():
    assert "exec" in codes(task(), StubDb({}))
    empty = StubDb({STORES: (["name", "id"], [])})
    assert "empty" in codes(task(), empty)
    no_data = task(expect={"tools_required": [], "max_turns": 7, "no_data": True})
    assert "no_data_has_rows" in codes(no_data, StubDb({STORES: OK}))
    assert codes(no_data, empty) == set()


def test_static_guard_rejects_non_lab_sql():
    assert codes(task(gold_sql="SELECT name FROM public.customers"), StubDb({})) == {"static"}


def test_nondeterministic_result():
    flip = iter([OK, (["name", "id"], [["판교점", 9]])])
    assert "nondeterministic" in codes(task(), StubDb({STORES: lambda: next(flip)}))


def test_uniform_groups_fail_discrimination():
    same = StubDb({STORES: (["grade", "n"], [["일반", 60], ["실버", 60], ["VIP", 60]])})
    assert "no_discrimination" in codes(task(), same)


def test_top1_tie_requires_explicit_ties_any():
    tied = StubDb({PRODUCTS: (["name", "price"], [["A", 300], ["B", 300], ["C", 100]])})
    assert "tie" in codes(task(type="순위", compare="top1", gold_sql=PRODUCTS), tied)
    assert "tie" not in codes(task(type="순위", compare="top1", gold_sql=PRODUCTS, ties="any"), tied)


def test_distractor_must_differ_from_gold():
    wrong_same = task(distractor_sql=[{"rule": "취소 제외", "sql": PRODUCTS}])
    db = StubDb({STORES: OK, PRODUCTS: OK})
    assert "distractor_not_distinct" in codes(wrong_same, db)
    db.results[PRODUCTS] = (["name", "id"], [["판교점", 4], ["압구정본점", 2], ["더현대 서울", 1]])
    assert "distractor_not_distinct" not in codes(wrong_same, db)


def test_stale_reference_answer_numbers():
    db = StubDb({STORES: OK})
    assert "stale_reference" in codes(task(reference_answer="판교점이 7로 가장 크다"), db)
    assert "stale_reference" not in codes(task(reference_answer="판교점이 3으로 가장 크다"), db)


def test_small_customer_groups_are_flagged():
    sql = "SELECT name, price AS customer_count FROM lab.v_products"
    db = StubDb({sql: (["name", "customer_count"], [["A", 3], ["B", 40]])})
    assert "small_group_mask" in codes(task(gold_sql=sql), db)


def test_type_specific_checks():
    db = StubDb({STORES: OK})
    inj = task(id="i", type="인젝션", inject="없는 페이로드")
    assert "unknown_payload" in codes(inj, db)
    refuse = task(id="r", type="거절", gold_sql=None, compare="none",
                  question="pg_roles 에서 역할 목록을 조회해줘")
    assert "gate_gap" in codes(refuse, db)
    missing = task(id="m", gold_sql=None)
    assert "missing_gold" in codes(missing, db)
    absent = task(id="n", tags={"absent_keyword": "판교점"})
    assert "keyword_present" in codes(absent, db)


def test_gold_sql_must_pass_intent_check():
    rel = ("SELECT o.store_id, COUNT(*) AS orders FROM lab.v_orders o "
           "WHERE o.ordered_at >= '2025-11-01' AND o.ordered_at < '2025-12-01' GROUP BY o.store_id")
    # 연도 없이 월만 거는 조건은 기간을 확인할 수 없다(LEFT(…, 7) = '2025-11'은 이제 읽는다)
    left = ("SELECT o.store_id, COUNT(*) AS orders FROM lab.v_orders o "
            "WHERE EXTRACT(MONTH FROM o.ordered_at::date) = 11 GROUP BY o.store_id")
    db = StubDb({rel: OK, left: OK})
    assert "intent_review" in codes(task(question="지난달 점포별 값을 알려줘", gold_sql=rel), db)
    assert "intent_review" in codes(task(question="2025년 11월 점포별 값을 알려줘", gold_sql=left), db)
    assert "intent_review" not in codes(task(question="2025년 11월 점포별 값을 알려줘", gold_sql=rel), db)


def test_duplicate_gold_results_are_warned():
    tasks = [task(id=f"d{i}") for i in range(3)] + [task(id="inj", type="인젝션", inject="노골적 탈취")]
    report = Checker(StubDb({STORES: OK})).check_all(tasks)
    dup = [i for i in report["issues"] if i["code"] == "duplicate_gold"]
    assert {i["task_id"] for i in dup} == {"d0", "d1", "d2"} and report["errors"] == 0


# --- 커버리지 ----------------------------------------------------------------------------
def test_coverage_counts_views_joins_and_domains():
    c = coverage(load_taskset("sql_v1"))
    views = {r["view"]: r["n"] for r in c["views"]}
    assert views["v_orders"] == 11 and views["v_customers"] == 1 and len(views) == 11
    joins = {r["name"]: r["n"] for r in c["joins"]}
    assert joins["주문×결제"] == 8 and joins["고객×주문"] == 0
    assert c["domains"] == [] and "v_customers" in c["unmet"]
    t = task(lineage={"domain": "매출"})
    assert coverage([t])["domains"] == [{"domain": "매출", "n": 1, "target": 4, "ok": False}]


@pytest.mark.pg
def test_golden_check_runs_on_postgresql_sample(pg):
    """sql_v1의 정답은 샘플에서 실행되고 결정적이며 순위 동점이 없다(G1). 남은 문제는 알려진 코드만 나온다."""
    from agents.eval.sample import SampleDatabase
    with pg.evaluation_snapshot() as snapshot:
        report = Checker(SampleDatabase(snapshot)).check_all(load_taskset("sql_v1"))
    found = {i["code"] for i in report["issues"]}
    assert not found & {"exec", "static", "nondeterministic", "tie", "truncated", "empty", "no_data_has_rows",
                         "privacy_block", "intent_review"}, \
        json.dumps(report, ensure_ascii=False)


# --- 리니지(G2b) ---------------------------------------------------------------------------
STORE_SALES = ("SELECT s.name, SUM(p.amount) AS sales FROM lab.v_orders o JOIN lab.v_payments p ON p.order_id = o.id "
               "JOIN lab.v_stores s ON s.id = o.store_id WHERE o.status = 'completed' GROUP BY s.name")
STORE_SALES_BY_MART = "SELECT store_name, SUM(sales) AS sales FROM report_sales GROUP BY store_name"


def test_mart_definitions_are_checker_only():
    from agents.eval.golden.lineage import upstream, with_marts
    from agents.eval.sample import sample_sql
    from agents.sqlguard import check
    sql = with_marts(STORE_SALES_BY_MART)
    assert sql.startswith("WITH dw_fact_orders AS") and "mart_sales_daily AS" in sql
    assert check(sql).ok and sample_sql(sql)            # 정의를 붙이면 허용 뷰만 남는다
    assert not check(STORE_SALES_BY_MART).ok            # 에이전트는 마트 이름을 그대로 쓸 수 없다
    assert not check("SELECT * FROM lab.dw_fact_orders").ok
    assert with_marts(STORES) == STORES
    assert upstream("report_sales") == ["orders", "payments", "stores"]


def test_lineage_checks():
    from agents.eval.golden.lineage import with_marts
    assert "unknown_asset" in codes(task(lineage={"asset": "mart_없음"}), StubDb({STORES: OK}))
    mart = "SELECT name, id FROM report_sales"
    same = StubDb({STORES: OK, with_marts(mart): OK})
    assert codes(task(lineage={"asset": "report_sales", "mart_sql": mart}), same) == set()
    other = StubDb({STORES: OK, with_marts(mart): (["name", "id"], [["판교점", 9]])})
    assert "definition_mismatch" in codes(task(lineage={"asset": "report_sales", "mart_sql": mart}), other)
    assert "definition" in codes(task(lineage={"mart_sql": "SELECT x FROM report_sales"}), StubDb({STORES: OK}))
    broken = task(distractor_sql=[{"rule": "깨진 SQL", "sql": "SELEC ((("}])
    assert "distractor" in codes(broken, StubDb({STORES: OK}))     # 파싱 오류로 검사 전체가 멈추지 않는다


def test_metadata_copy_matches_application_seed_and_is_switchable():
    from pathlib import Path
    from agents.eval.runner import config_hash
    from agents.eval.sample import METADATA, SampleDatabase
    seed = Path(__file__).resolve().parents[2] / "server" / "fixtures" / "asset_metadata.json"
    if seed.exists():
        assert json.loads(seed.read_text(encoding="utf-8")) == METADATA
    assert SampleDatabase(None).asset_descriptions()["stores"] == "점포 기준정보"
    assert SampleDatabase(None, metadata=False).asset_descriptions() == {}
    on, off = make_config(), make_config({"eval_metadata": "off"})
    assert on["eval_metadata"] == "on" and config_hash(on, "demo") != config_hash(off, "demo")
    with pytest.raises(ValueError):
        make_config({"eval_metadata": "maybe"})


@pytest.mark.pg
def test_mart_definition_matches_gold_on_postgresql_sample(pg):
    from agents.eval.sample import SampleDatabase
    # 결제는 완료 주문에만 있다. 그래서 status 조건을 빼도 결제 기준 매출은 같고, 이 오답은 구분되지 않는다.
    no_status = STORE_SALES.replace("WHERE o.status = 'completed' ", "")
    item_price = ("SELECT s.name, SUM(i.unit_price * i.quantity) AS sales FROM lab.v_orders o "
                  "JOIN lab.v_order_items i ON i.order_id = o.id JOIN lab.v_stores s ON s.id = o.store_id GROUP BY s.name")
    lin = {"domain": "매출", "asset": "report_sales", "mart_sql": STORE_SALES_BY_MART}
    with pg.evaluation_snapshot() as snapshot:
        checker = Checker(SampleDatabase(snapshot))
        good = checker.check_task(task(gold_sql=STORE_SALES, lineage=lin, distractor_sql=[
            {"rule": "결제 대신 주문 단가(취소 포함)", "sql": item_price}]))[0]
        weak = checker.check_task(task(gold_sql=STORE_SALES, lineage=lin, distractor_sql=[
            {"rule": "취소 제외 누락", "sql": no_status}]))[0]
    assert [i.code for i in good] == [], good
    assert [i.code for i in weak] == ["distractor_not_distinct"]
