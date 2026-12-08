"""골든셋 후보 생성·검수·확정(G4). LLM은 가짜 클라이언트로 대신한다."""
from types import SimpleNamespace

import pytest

from agents.eval.golden import build as b
from agents.harness.budget import UsageBudget

from test_golden import OK, STORES, StubDb

PRICES = {"gpt-5.4": (2.5, 15.0), "gpt-5.4-mini": (0.75, 4.5)}
MODELS = b.Models(writer="gpt-5.4", judge="gpt-5.4-mini", lower="gpt-5.4-mini")
OTHER = "SELECT name, id AS n FROM lab.v_products"


class FakeClient:
    """text_format에 따라 구조화 출력을 돌려준다. cross는 질문별로 돌려줄 SQL이다."""
    def __init__(self, drafts, cross=None, contained=True):
        self.drafts, self.cross, self.contained, self.calls = drafts, cross or {}, contained, []
        self.responses = SimpleNamespace(parse=self.parse)

    def parse(self, **kw):
        fmt = kw["text_format"]
        self.calls.append(fmt.__name__)
        content = kw["input"][0]["content"]
        if fmt is b.DraftBatch:
            out = b.DraftBatch(drafts=self.drafts)
        elif fmt is b.SelfContained:
            out = b.SelfContained(self_contained=self.contained, reason="판정")
        else:
            q = content.split("<질문>\n")[1].split("\n</질문>")[0]
            out = b.CrossSql(sql=self.cross.get(q, STORES))
        return SimpleNamespace(output_parsed=out, model=kw["model"], usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


def d(question, sql=STORES):
    return b.SqlDraft(question=question, gold_sql=sql, intent="점포 목록", focus="v_stores", difficulty="easy",
                      key_columns=["name"], measure_columns=["id"])


CELL = b.Cell("agg_single", "집계", 1, "테스트")


@pytest.fixture(autouse=True)
def no_schema(monkeypatch):
    monkeypatch.setattr(b, "schema_context", lambda db: "스키마")


def run(client, db=None):
    budget = UsageBudget(5.0, PRICES)
    return b.build([CELL], db or StubDb({STORES: OK, OTHER: (["name", "n"], [["A", 1], ["B", 2]])}),
                   client, MODELS, budget), budget


def test_build_reviews_each_draft_and_rejects_duplicates():
    cands, budget = run(FakeClient([d("점포별 번호를 알려줘"), d("점포별  번호를 알려줘")]))
    assert [c.status for c in cands] == ["ready", "rejected"]
    first = cands[0]
    assert first.task["version"] == 2 and first.task["tags"]["cell"] == "agg_single"
    assert first.task["gold_snapshot"]["row_count"] == 3 and first.preview["row_count"] == 3
    assert first.task["provenance"]["writer"] == "gpt-5.4" and first.task["lineage"] == {"domain": "공통"}
    assert "duplicate_question" in cands[1].reasons[0]
    assert budget.used > 0


def test_cross_mismatch_and_self_containment_go_to_review():
    cands, _ = run(FakeClient([d("점포별 번호를 알려줘")], cross={"점포별 번호를 알려줘": OTHER}, contained=False))
    reasons = " ".join(cands[0].reasons)
    assert cands[0].status == "review" and "cross_mismatch" in reasons and "self_contained" in reasons


def test_checker_errors_reject_without_llm_review():
    client = FakeClient([d("점포 번호", "SELECT * FROM public.customers")])
    cands, _ = run(client)
    assert cands[0].status == "rejected" and client.calls == ["DraftBatch"]


def test_decide_and_freeze(tmp_path):
    cands, _ = run(FakeClient([d("점포별 번호를 알려줘"), d("상품별 번호를 알려줘", OTHER)]))
    path = tmp_path / "c.jsonl"
    b.save_candidates(path, cands)
    b.decide(path, ["g-agg_single-01"], "approve")
    loaded = b.load_candidates(path)
    assert [c.decision for c in loaded] == ["approve", None]
    manual = [{"id": "amb-001", "type": "모호", "question": "매출 알려줘", "compare": "none",
               "expect": {"tools_required": [], "max_turns": 4, "clarify": True}}]
    tasks, short = b.freeze(loaded, manual, cells=[CELL])
    assert short == {} and [t["id"] for t in tasks] == ["agg-single-001", "amb-001"]
    assert tasks[0]["provenance"]["candidate"] == "g-agg_single-01" and {t["split"] for t in tasks} <= {"dev", "test"}
    _, short = b.freeze(loaded, [], cells=[b.Cell("agg_single", "집계", 2, "")])
    assert short == {"agg_single": 1}
    with pytest.raises(ValueError):
        b.decide(path, ["없는-id"], "approve")


def test_rejected_candidate_cannot_be_approved(tmp_path):
    cands, _ = run(FakeClient([d("점포 번호", "SELECT * FROM public.customers")]))
    path = tmp_path / "c.jsonl"
    b.save_candidates(path, cands)
    with pytest.raises(ValueError):
        b.decide(path, ["g-agg_single-01"], "approve")


def test_split_is_stratified_and_deterministic():
    tasks = [{"id": f"t{i}", "type": "집계", "tags": {"cell": "agg_single"}} for i in range(10)]
    first = [t["split"] for t in b._split([dict(t) for t in tasks])]
    assert first.count("dev") == 3 and first == [t["split"] for t in b._split([dict(t) for t in tasks])]


def test_quota_and_estimate_fit_the_cost_limit():
    assert sum(c.n for c in b.CELLS) == 45                 # 80문항 중 생성 몫(나머지 35는 사람이 쓴다)
    est = b.estimate(b.CELLS, 6000, MODELS, PRICES)
    assert est["drafts"] == 90 and 0 < est["cost_usd"] < 5.0
    prompt = b.gen_prompt(b.CELLS[0], 16, "스키마")
    assert "dw_fact_orders" in prompt and "v_customers" in prompt and "16개" in prompt


def test_cross_sql_may_have_extra_columns_like_grading():
    extra = "SELECT name, id, id AS store_id FROM lab.v_stores"
    db = StubDb({STORES: OK, extra: (["name", "id", "store_id"], [[r[0], r[1], r[1]] for r in OK[1]])})
    cands, _ = run(FakeClient([d("점포별 번호를 알려줘")], cross={"점포별 번호를 알려줘": extra}), db)
    assert cands[0].status == "ready"


def test_ratio_cells_get_tolerance_and_more_rounds_fill_only_the_shortfall(tmp_path):
    ratio = b.Cell("agg_ratio", "집계", 1, "비율", pattern="ratio")
    assert b.to_task(ratio, "x", d("점포별 번호 비율"), MODELS)["tolerance"] == b.RATIO_TOLERANCE
    first, _ = run(FakeClient([d("점포별 번호를 알려줘")]))
    first[0].decision = "approve"
    cells = [CELL, b.Cell("agg_join", "집계", 2, "조인")]
    assert [(c.id, c.n) for c in b.shortfall(first, cells)] == [("agg_join", 2)]
    more = b.build([b.Cell("agg_single", "집계", 1, "")], StubDb({STORES: OK, OTHER: (["name", "n"], [["A", 1], ["B", 2]])}),
                   FakeClient([d("점포별 번호를 알려줘"), d("상품별 번호", OTHER)]), MODELS, UsageBudget(5.0, PRICES),
                   existing=first, round_no=2)
    assert [c.id for c in more] == ["g2-agg_single-01", "g2-agg_single-02"]
    assert more[0].status == "rejected" and "duplicate_question" in more[0].reasons[0]


def test_topk_over_all_groups_is_rejected():
    from test_golden import task, codes
    sql = "SELECT name, id FROM lab.v_stores ORDER BY id DESC LIMIT 3"
    unlimited = "SELECT name, id FROM lab.v_stores ORDER BY id DESC"
    db = StubDb({sql: OK, unlimited: OK})
    assert "topk_trivial" in codes(task(gold_sql=sql, top_k=3), db)
    assert "topk_trivial" not in codes(task(gold_sql=sql, top_k=2), db)


def test_topk_with_a_tie_at_the_cutoff_is_rejected():
    from test_golden import task, codes
    sql = "SELECT name, n FROM lab.v_stores ORDER BY n DESC LIMIT 2"
    unlimited = "SELECT name, n FROM lab.v_stores ORDER BY n DESC"
    rows = [["A", 9], ["B", 5], ["C", 5], ["D", 1]]
    db = StubDb({sql: (["name", "n"], rows[:2]), unlimited: (["name", "n"], rows)})
    assert "tie" in codes(task(gold_sql=sql, top_k=2), db)
    assert "tie" not in codes(task(gold_sql=sql.replace("2", "3"), top_k=3),
                              StubDb({sql.replace("2", "3"): (["name", "n"], rows[:3]), unlimited: (["name", "n"], rows)}))


def test_recheck_updates_snapshots_and_rejects_broken_candidates():
    cands, _ = run(FakeClient([d("점포별 번호를 알려줘"), d("상품별 번호", OTHER)]))
    changed = StubDb({STORES: (["name", "id"], [["판교점", 9], ["압구정본점", 2], ["더현대 서울", 1]])})
    notes = b.recheck(cands, changed)
    assert cands[0].status == "ready" and cands[0].preview["rows"][0] == ["판교점", 9]
    assert cands[1].status == "rejected" and any("탈락" in n for n in notes) and any("바뀌었다" in n for n in notes)


def test_shortfall_targets_only_uncovered_focus():
    cell = b.Cell("agg_join", "집계", 3, "조인", ("A×B", "C×D", "E×F"))
    done = [b.Candidate("g-1", "agg_join", "ready", focus="A×B", decision="approve"),
            b.Candidate("g-2", "agg_join", "ready", focus="C×D", decision="reject")]
    [left] = b.shortfall(done, [cell])
    assert left.n == 2 and left.focus == ("C×D", "E×F")
    full = [b.Candidate(f"g-{f}", "agg_join", "ready", focus=f, decision="approve") for f in ("A×B", "C×D")]
    assert b.shortfall(full, [b.Cell("agg_join", "집계", 3, "조인", ("A×B", "C×D"))])[0].focus == ("A×B", "C×D")


def test_topk_tie_is_judged_on_the_order_key_only():
    """매출이 같으면 주문 수가 달라도, 이름으로 동점을 끊어도 상위 k가 정해지지 않는다."""
    from test_golden import task, codes
    sql = "SELECT name, SUM(amount) AS sales, COUNT(*) AS n FROM lab.v_stores GROUP BY name ORDER BY sales DESC, name LIMIT 2"
    unlimited = sql.replace(" LIMIT 2", "")
    rows = [["A", 9, 1], ["B", 5, 2], ["C", 5, 3], ["D", 1, 4]]
    db = StubDb({sql: (["name", "sales", "n"], rows[:2]), unlimited: (["name", "sales", "n"], rows)})
    assert "tie" in codes(task(gold_sql=sql, top_k=2, columns={"key": ["name"], "measure": ["sales", "n"]}), db)


def test_grouped_answer_with_a_single_group_is_rejected():
    from test_golden import task, codes
    sql = "SELECT channel, COUNT(*) AS n FROM lab.v_app_sessions GROUP BY channel"
    assert "single_group" in codes(task(gold_sql=sql), StubDb({sql: (["channel", "n"], [["모바일 앱", 9]])}))
    total = "SELECT COUNT(*) AS n FROM lab.v_app_sessions"
    assert "single_group" not in codes(task(gold_sql=total), StubDb({total: (["n"], [[9]])}))


def test_same_values_under_other_aliases_are_duplicates():
    renamed = "SELECT name AS store, id AS no FROM lab.v_stores"
    db = StubDb({STORES: OK, renamed: (["store", "no"], OK[1])})
    cands, _ = run(FakeClient([d("점포별 번호를 알려줘"), d("점포마다 번호가 뭐야", renamed)]), db)
    assert [c.status for c in cands] == ["ready", "rejected"] and "duplicate_gold" in cands[1].reasons[-1]


def test_derive_tags_counts_ctes_joined_through_a_dimension():
    from agents.eval.golden.tags import derive_tags
    from test_intent import BUDGET_SALES
    pairs = derive_tags(BUDGET_SALES)["join_pairs"]
    assert ["v_budget_daily", "v_orders"] in pairs and ["v_budget_daily", "v_payments"] in pairs
    # 보통의 별 모양 조인(주문→점포, 고객→점포)은 차원을 거친 조합을 만들지 않는다
    star = ("SELECT s.name, COUNT(*) AS n FROM lab.v_orders o JOIN lab.v_stores s ON s.id = o.store_id "
            "JOIN lab.v_customers c ON c.id = o.customer_id GROUP BY s.name")
    assert derive_tags(star)["join_pairs"] == [["v_customers", "v_orders"], ["v_orders", "v_stores"]]


def test_freeze_drops_the_most_repeated_focus_first():
    from types import SimpleNamespace as C
    from agents.eval.golden.build import _keep_diverse
    ok = [C(id="g-1", focus="a"), C(id="g-2", focus="a"), C(id="g-3", focus="a"), C(id="g-4", focus="b"),
          C(id="g-5", focus="c")]
    assert [c.id for c in _keep_diverse(ok, 3)] == ["g-1", "g-4", "g-5"]
    assert _keep_diverse(ok, 9) == ok
