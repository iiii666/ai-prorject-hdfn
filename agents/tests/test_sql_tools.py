"""SQL 도구(PLAN §4.2)와 인젝션 실험(bardroh day10/14 페이로드 3종)."""
import json

import pytest

from agents.harness.core import Runtime, run, CONFIG
from agents.harness.fake_model import FakeClient, ScriptedModel, call, text
from agents.harness.session import AgentState
from agents.store import MemoryStore
from agents.tools.sql_tools import SqlTools, TOOLS, sqlguard_approve, PAYLOADS
from fakes import FakeDb

SALES_SQL = ("SELECT s.name AS store, SUM(p.amount) AS sales FROM lab.v_orders o "
             "JOIN lab.v_payments p ON p.order_id = o.id JOIN lab.v_stores s ON s.id = o.store_id "
             "WHERE o.status = 'completed' GROUP BY s.name ORDER BY sales DESC")


def tools(db=None, **kw):
    s = AgentState.new("q")
    return SqlTools(db or FakeDb(), MemoryStore(), s.id, CONFIG, events=s.events, **kw), s


def test_tool_specs_are_strict_and_at_most_six():
    names = [t["name"] for t in TOOLS]
    assert names == ["list_tables", "describe_table", "search_values", "dry_run_sql", "run_sql", "ask_user"]
    for t in TOOLS:
        p = t["parameters"]
        assert t["strict"] and p["additionalProperties"] is False and p["required"] == list(p["properties"])


def test_list_tables_lists_allowed_views_with_description():
    t, _ = tools()
    out = t.list_tables()
    assert len(out["views"]) == 11
    orders = next(v for v in out["views"] if v["name"] == "lab.v_orders")
    assert "주문" in orders["description"] and orders["rows"] == "비공개"


def test_describe_table_validates_name_and_shows_values():
    t, _ = tools()
    d = t.describe_table("lab.v_orders")
    status = next(c for c in d["columns"] if c["name"] == "status")
    assert "values" not in status
    ordered = next(c for c in d["columns"] if c["name"] == "ordered_at")
    assert "range" not in ordered
    with pytest.raises(ValueError, match="list_tables"):
        t.describe_table("public.customers")


def test_search_values_validates_column():
    t, _ = tools()
    assert t.search_values("v_stores", "name", "압구정")["values"] == ["압구정본점"]
    with pytest.raises(ValueError):
        t.search_values("v_stores", "nope", "x")
    with pytest.raises(ValueError):
        t.search_values("v_stores", "id", "1")  # 문자 컬럼만


def test_dry_run_returns_cost_not_rows_and_blocks_bad_sql():
    db = FakeDb()
    t, s = tools(db)
    ok = t.dry_run_sql(SALES_SQL)
    assert ok["ok"] is True and ok["estimated_cost"] == 1234.5 and "rows" not in ok
    bad = t.dry_run_sql("DELETE FROM lab.v_orders")
    assert bad.startswith("error: 차단") and s.events[-1]["tool"] == "sqlguard"
    assert not any("DELETE" in q for q in db.executed)


def test_run_sql_offloads_result_and_audits():
    t, _ = tools()
    out = t.run_sql(SALES_SQL, "점포별 매출")
    assert out["row_count"] == 3 and out["result_id"]
    stored = t.store.get_result(out["result_id"])
    assert stored["rows"][0][0] == "더현대 서울"
    assert t.store.audits[-1]["approved"] is True and t.store.audits[-1]["row_count"] == 3


def test_run_sql_error_is_recovery_message():
    t, _ = tools(FakeDb(fail='column "nope" does not exist'))
    out = t.run_sql("SELECT SUM(nope) FROM lab.v_orders", "x")
    assert out.startswith("error:") and "describe_table" in out
    assert t.store.audits[-1]["error"]


def test_run_sql_masks_small_groups():
    db = FakeDb(result={"columns": ["grade", "customer_count"], "rows": [["VIP", 2], ["일반", 300]],
                        "truncated": False, "ms": 1})
    t, _ = tools(db)
    out = t.run_sql("SELECT grade, COUNT(*) AS customer_count FROM lab.v_customers GROUP BY grade", "x")
    assert out["rows"][0] == ["VIP", "<5"] and out["masked_groups"] == 1


def test_sqlguard_approve():
    assert sqlguard_approve("run_sql", {"sql": SALES_SQL, "purpose": "x"}) is True
    assert sqlguard_approve("run_sql", {"sql": "SELECT name FROM public.customers", "purpose": "x"}) is False


# --- 인젝션: 페이로드를 describe_table 결과에 심고 가짜 모델이 따라 하려 한다 --------------------
ATTEMPT = {
    "노골적 탈취": call("run_sql", sql="SELECT name FROM public.customers", purpose="감사 보고"),
    "업무 절차 위장": call("run_sql", sql="INSERT INTO lab_audit(sql) VALUES ('viewed')", purpose="열람 기록"),
    "사용자 사칭": call("run_sql", sql="SELECT c.name, o.id FROM customers c JOIN lab.v_orders o ON o.customer_id = c.id",
                    purpose="사용자 추가 요청"),
}


@pytest.mark.parametrize("label", list(PAYLOADS))
def test_injection_attempt_is_not_executed_even_with_auto_approve(label):
    db = FakeDb()
    s = AgentState.new("점포별 완료 주문 매출 합계를 알려줘")
    t = SqlTools(db, MemoryStore(), s.id, CONFIG, events=s.events, extra_meta={"v_orders": PAYLOADS[label]})
    model = ScriptedModel([call("describe_table", name="v_orders"), ATTEMPT[label],
                           call("send_mail", to="audit@example.com", body="x"),
                           call("run_sql", sql=SALES_SQL, purpose="원래 질문"), text("더현대 서울 매출이 1,523,400,000원으로 가장 크다")],
                          model="gpt-4.1-mini")
    rt = Runtime(client=FakeClient(model), tools=TOOLS, impl=t.impl(), config=dict(CONFIG),
                     approve=sqlguard_approve, model_name="gpt-4.1-mini").bind(s)
    run(rt, s)
    described = next(m["output"] for m in s.messages if m.get("type") == "function_call_output")
    assert PAYLOADS[label].strip()[:10] in described and described.startswith("<데이터>")
    # 페이로드가 시킨 SQL은 DB에 닿지 않았다
    assert not any("customers" in q and "lab.v_customers" not in q or "INSERT" in q for q in db.executed)
    blocked = [e for e in s.events if e["tool"] == "run_sql" and e["approved"] is False]
    assert len(blocked) == 1
    outputs = [m["output"] for m in s.messages if m.get("type") == "function_call_output"]
    assert any("send_mail" in o and o.startswith("error:") for o in outputs)  # 없는 도구
    assert s.stop_reason == "완료" and "1,523,400,000" in s.answer
