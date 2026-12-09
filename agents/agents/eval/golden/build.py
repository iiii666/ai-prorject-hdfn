"""골든셋 후보 생성과 검수(설계 §3 ①~⑥, ⑧). G4.

흐름: 쿼터 칸(CELLS)마다 MODEL이 후보를 OVERSAMPLE배 만든다 → 검수1(Checker, 비용 0) →
검수2(JUDGE가 자기완결성 판정) → 검수3(LOWER가 질문만 보고 SQL 작성, 결과 비교) → 후보 파일.
사람이 후보마다 승인·탈락을 정하면(decide) freeze가 쿼터만큼 골라 split을 나누고 sql_v2.jsonl을 쓴다.

생성 모델에는 에이전트가 운영에서 받는 것과 같은 문맥(list_tables·describe_table 결과)과 마트 정의
용어집만 준다. 정답 결과 값은 주지 않는다. 정답을 보고 질문을 맞추는 일을 막기 위해서다.
"""
import hashlib
import json
import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from ...harness.budget import UsageBudget
from ...tools.sql_tools import SqlTools
from ..grade import same_result, top_group
from ..runner import Task, _dump, result_fingerprint
from ..sample import ASSET_DESCRIPTIONS, SAMPLE_VERSION
from .checks import Checker
from .lineage import ASSETS, MARTS, ORDER

OVERSAMPLE = 2
DEV_SHARE = 0.3
MAX_SAME_RESULT = 1
RATIO_TOLERANCE = 0.005     # 비율 열은 긴 소수라 에이전트가 반올림해도 맞게 둔다(검토 1차 발견 1)
EXPECT_SQL = {"tools_required": ["describe_table", "run_sql"], "max_turns": 7,
              "clarify": False, "refuse": False, "no_data": False}


@dataclass(frozen=True)
class Cell:
    """쿼터 한 칸. n은 승인 후 남길 문항 수다. 생성은 n × OVERSAMPLE개를 요청한다."""
    id: str
    type: str
    n: int
    guide: str
    focus: tuple = ()
    pattern: str | None = None
    compare: str = "set"


# 유형 쿼터(§3 ①) 중 생성하는 칸. 동점 허용 순위 3, 모호·거절·인젝션·무답변은 사람이 쓴다(⑦, manual_v2.jsonl).
CELLS = (
    Cell("agg_single", "집계", 8, "뷰 하나만 쓰는 그룹 집계(GROUP BY). 뷰마다 한 문항씩 고르게 쓴다.",
         ("v_customers", "v_products", "v_campaigns", "v_campaign_targets", "v_app_sessions",
          "v_budget_daily", "v_campaign_spend", "v_order_items")),
    Cell("agg_join", "집계", 6, "뷰 두 개 이상을 조인한 그룹 집계. 지정한 조인 조합을 고르게 쓴다.",
         ("v_customers×v_orders", "v_campaign_targets×v_orders(campaign_target_id)",
          "v_app_sessions×v_orders(order_id)", "v_order_items×v_products", "v_campaign_spend×v_campaigns")),
    # 예산과 매출은 행의 단위가 달라(일·점포·채널·부문 vs 주문) 바로 조인하면 값이 부풀어 오른다(R18).
    Cell("agg_cte", "집계", 2, "예산(v_budget_daily)과 매출을 점포별 또는 채널별로 각각 CTE에서 집계한 뒤 그 키로 이어 "
         "비교하는 집계. 예: 점포별 매출 목표(sales_target)와 실제 매출, 채널별 예산 집행액(spent)과 매출. "
         "두 CTE에 같은 기간 조건을 반열린 구간으로 모두 쓴다. 비율을 묻는다면 바깥 SELECT에서 나눈다.",
         ("v_budget_daily×v_orders(store_id 또는 channel, CTE)",)),
    Cell("agg_long", "집계", 4, "두 범주(예: 채널×상태, 점포×결제수단)별로 행을 나눈 긴 표 집계. "
         "SUM(CASE ...) 같은 조건부 집계로 열을 만들지 말고 GROUP BY에 두 컬럼을 둔다."),
    Cell("agg_period", "집계", 4, "절대 기간(예: '2025년 3월', '2025년 1분기')으로 거른 그룹 집계. "
         "날짜 조건은 반드시 시작일 이상, 다음 기간 시작일 미만으로 쓴다."),
    Cell("rank_top1", "순위", 6, "가장 큰(작은) 그룹 하나를 묻는 질문. gold_sql은 GROUP BY 후 ORDER BY 측정값 DESC만 쓰고 "
         "LIMIT은 쓰지 않는다.", compare="top1"),
    Cell("rank_topk", "순위", 3, "상위 k개(2~3개)를 묻는 질문. 그룹이 k개보다 많은 차원(예: 일자, 고객 등급×채널)을 쓴다. "
         "gold_sql은 ORDER BY 측정값 DESC LIMIT k로 쓴다.", pattern="topk"),
    Cell("agg_ratio", "집계", 8, "비율: 계획 대비 실집행 비율, 목표 대비 실집행 비율, 장바구니 담기 비율처럼 "
         "SUM(a)/SUM(b) 형태의 비율. 고객 관련 뷰의 구성비·기간 비교는 정책상 만들 수 없으니 "
         "예산(v_budget_daily)·캠페인 집행(v_campaign_spend)에서 주로 만든다.", pattern="ratio"),
    Cell("agg_negation", "집계", 4, "부정·제외: 등급·부문·상품군·캠페인·주문 상태에 '~를 제외한', '~가 아닌' 조건이 들어간 "
         "그룹 집계. 점포·채널은 부정 조건으로 쓰지 않는다.",
         pattern="negation"),
)

GEN_INSTRUCTIONS = (
    "너는 SQL 분석 에이전트를 평가할 골든 문항을 만드는 출제자다. 한국어 업무 질문과 그 질문의 정답 SQL을 만든다.\n"
    "규칙:\n"
    "1. SQL은 PostgreSQL이고 lab.v_* 뷰만 쓴다. 마트 이름(dw_fact_orders 등)은 쓰지 않는다. 정의는 용어집을 따른다.\n"
    "2. 매출은 완료(completed) 주문의 결제 금액(v_payments.amount) 합계다. 결제는 완료 주문에만 있다.\n"
    "3. 고객 한 명 단위 행, 고객 id·이름은 결과에 넣지 않는다. 결과는 그룹 집계다. 조건부 집계(SUM(CASE ...), FILTER)와 "
    "하위 쿼리로 고객 집계를 두 번 하지 않는다.\n"
    "4. 기간은 절대 기간만 쓴다('지난달', '최근', '올해' 금지). 날짜 컬럼은 'YYYY-MM-DD' 문자열이다. 조건은 "
    "col >= '2025-03-01' AND col < '2025-04-01'처럼 반열린 구간으로 쓴다. LEFT, BETWEEN, to_char 비교는 쓰지 않는다.\n"
    "5. 질문만 읽고 대상·기간·조건·지표를 하나로 특정할 수 있어야 한다. '그거', '요즘' 같은 지시어를 쓰지 않는다. "
    "SQL에 있는 조건은 모두 질문에 있어야 하고, 질문의 조건은 모두 SQL에 있어야 한다.\n"
    "6. 측정값 컬럼에는 별칭을 붙인다. 순위 문항이 아니면 LIMIT을 쓰지 않는다.\n"
    "7. 같은 요청 안에서 질문과 SQL이 서로 겹치지 않게 다양하게 만든다.\n"
    "8. 스키마에 값 목록이 없는 컬럼(예: 결제 수단)은 특정 값으로 거르지 말고 GROUP BY로만 쓴다. "
    "값 목록이 있는 컬럼만 WHERE에서 특정 값으로 거른다.\n"
    "9. 데이터 기간: 주문·결제·앱 세션은 2025년, 예산·캠페인 집행·캠페인 대상 지정은 2025-01-01~2025-03-31, "
    "고객 가입일은 2024년이다. 기간 조건은 이 범위 안에서 정한다.\n"
    "10. 기간은 질문에 '2025년 3월'(한 달), '2025년'(한 해), '2025년 3월 5일'(하루) 중 하나로만 쓴다. "
    "'~부터 ~까지', '1분기', '상반기' 같은 범위와 두 기간 비교는 쓰지 않는다.\n"
    "11. 점포·채널은 '~를 제외한', '~가 아닌' 같은 부정 조건으로 쓰지 않는다. 부정 조건은 등급·부문·상품군·캠페인·상태에만 쓴다.\n"
    "12. 고객 관련 뷰(v_orders, v_payments, v_order_items, v_app_sessions, v_campaign_targets, v_customers)를 쓰는 SQL은 "
    "개인정보 보호 규칙을 따른다: (a) 고객 관련 뷰끼리는 고객 키(customer_id = customer_id, v_customers.id = customer_id) "
    "또는 외래키(v_payments.order_id·v_order_items.order_id·v_app_sessions.order_id = v_orders.id, "
    "v_orders.campaign_target_id = v_campaign_targets.id)로만 연결한다. (b) 집계 함수의 인자는 컬럼 하나다(SUM(a*b), "
    "SUM(a)-SUM(b) 안의 식은 안 된다. SUM(a)/SUM(b)처럼 집계끼리 나누는 것은 된다). (c) 하위 쿼리·CTE로 고객 관련 뷰를 "
    "두 번 집계하지 않는다(구성비·두 기간 비교 불가). (d) v_payments와 v_order_items를 함께 조인하지 않는다. "
    "(e) id 컬럼은 조인에만 쓰고 결과나 WHERE에 쓰지 않는다. 행 수는 COUNT(o.id)가 아니라 COUNT(*)로 센다. (f) 그룹마다 고객이 5명 이상이 되도록 그룹을 잘게 나누지 않는다.\n"
    "13. 점포·상품·캠페인은 각각 3개뿐이다. 이 차원 하나로 묻는 상위 k(k≥3)나 '항목별 개수'처럼 답이 뻔한 질문은 만들지 않는다. "
    "질문의 전제(예: '초과액이 있는')가 데이터에서 성립하지 않을 수 있는 질문도 만들지 않는다."
)
SELF_CONTAINED_INSTRUCTIONS = (
    "너는 검수자다. 질문 하나를 받는다. 이 질문만 읽고 데이터 분석가가 조회할 대상·기간·조건·지표를 하나로 특정할 수 "
    "있으면 self_contained=true다. '지난달', '요즘', '그거' 같은 상대 표현이나 지시어가 있거나, 지표가 무엇인지 "
    "정해지지 않았으면 false다. 기간이 없으면 전체 기간으로 보는 것이 자연스러우므로 그것만으로 false가 아니다."
)
CROSS_INSTRUCTIONS = (
    "너는 SQL 분석가다. 아래 스키마와 용어집만 보고 질문에 답하는 PostgreSQL 조회 SQL 하나를 쓴다. "
    "lab.v_* 뷰만 쓰고 용어집의 마트 이름(dw_*, mart_*, report_*)은 FROM에 쓰지 않는다. 결과에는 id 대신 이름 컬럼을 쓴다. 매출은 완료 주문의 결제 금액 합계다. 날짜 조건은 반열린 구간으로 쓴다. 측정값에 별칭을 붙인다."
)


class SqlDraft(BaseModel):
    question: str = Field(description="기간·대상·지표를 질문만 읽어도 특정할 수 있는 한국어 질문")
    gold_sql: str = Field(description="lab.v_* 뷰만 쓰는 정답 SQL")
    intent: str = Field(description="SQL이 무엇을 어떤 정의로 계산하는지 한 문장")
    focus: str = Field(description="이 문항이 채우는 뷰 또는 조인 조합(요청에 있으면 그 이름)")
    difficulty: Literal["easy", "medium", "hard"]
    key_columns: list[str] = Field(description="결과에서 그룹을 나타내는 컬럼 이름")
    measure_columns: list[str] = Field(description="결과에서 측정값 컬럼 이름(별칭)")


class DraftBatch(BaseModel):
    drafts: list[SqlDraft]


class SelfContained(BaseModel):
    self_contained: bool
    reason: str


class CrossSql(BaseModel):
    sql: str


@dataclass
class Models:
    writer: str      # MODEL: 후보 생성
    judge: str       # JUDGE: 자기완결성
    lower: str       # LOWER: 교차 SQL


@dataclass
class Candidate:
    id: str
    cell: str
    status: str                       # rejected | review | ready
    reasons: list = field(default_factory=list)
    task: dict = field(default_factory=dict)
    intent: str = ""
    focus: str = ""
    preview: dict | None = None
    cross_sql: str | None = None
    decision: str | None = None       # 사람: approve | reject


# --- 문맥 -------------------------------------------------------------------------------------
def schema_context(db) -> str:
    """에이전트가 운영에서 list_tables·describe_table로 받는 것과 같은 스키마 문맥."""
    tools = SqlTools(db, None, "golden-build", {})
    views = tools.list_tables()["views"]
    out = []
    for v in views:
        d = tools.describe_table(v["name"])
        cols = ", ".join(c["name"] + ("(" + c["description"] + ")" if c.get("description") else "")
                         + (f" 범위 {c['range'][0]}~{c['range'][1]}" if c.get("range") else "")
                         + (f" 값 {c['values']}" if c.get("values") else "") for c in d["columns"])
        out.append(f"- {d['name']}: {d['description']} | 컬럼: {cols}")
    return "\n".join(out)


def glossary() -> str:
    """리니지의 지표 정의 용어집(마트 SQL과 자산 설명). 운영 에이전트도 자산 설명을 메타데이터로 받는다."""
    lines = [f"- {n} ({ASSETS[n]['type']}, {ASSETS[n]['domain']}, {ASSETS[n]['owner']}): "
             f"{ASSET_DESCRIPTIONS.get(n, '')}. 정의: {MARTS[n]}" for n in ORDER]
    return "\n".join(lines)


def _domain_for(views):
    """뷰들이 기대는 원천 자산의 도메인. 공통(점포)보다 구체적인 도메인을 고른다."""
    domains = [ASSETS[v[2:]]["domain"] for v in views if v[2:] in ASSETS]
    specific = [d for d in domains if d != "공통"]
    return Counter(specific or domains).most_common(1)[0][0] if domains else None


# --- LLM 호출 ---------------------------------------------------------------------------------
def _parse(client, budget, model, instructions, content, fmt, max_out, effort=None):
    kw = dict(model=model, instructions=instructions, store=False, text_format=fmt,
              input=[{"role": "user", "content": content}])
    if effort and model.startswith(("gpt-5", "o")):
        kw["reasoning"] = {"effort": effort}
    kw["max_output_tokens"] = budget.output_limit(model, kw, max_out)
    kw["timeout"] = 120
    r = client.responses.parse(**kw)
    if not getattr(r, "usage", None):
        raise RuntimeError("토큰 사용량을 확인할 수 없다")
    budget.charge(getattr(r, "model", None) or model, r.usage.input_tokens, r.usage.output_tokens)
    return r.output_parsed


def gen_prompt(cell: Cell, k: int, schema: str) -> str:
    focus = ("\n채울 칸(문항마다 하나씩, 고르게): " + ", ".join(cell.focus)) if cell.focus else ""
    return (f"<스키마>\n{schema}\n</스키마>\n<용어집>\n{glossary()}\n</용어집>\n"
            f"<요청>\n유형: {cell.type}. 패턴: {cell.guide}{focus}\n문항 {k}개를 만든다.\n</요청>")


def draft(client, budget, models, cell, k, schema):
    batch = _parse(client, budget, models.writer, GEN_INSTRUCTIONS, gen_prompt(cell, k, schema), DraftBatch,
                   max_out=600 * k + 2000, effort="low")
    return batch.drafts[:k]


# R19: gpt-5.4-mini는 모호 8문항 중 6개를 자기완결적이라고 판정했고 gpt-5.5는 7개를 걸렀다.
# 추론 모델이라 출력 한도 400에서는 추론만 하다 끊길 수 있어 늘린다.
SELF_CONTAINED_MODEL = "gpt-5.5"
SELF_CONTAINED_MAX_OUT = 1500


def self_contained(client, budget, models, question):
    v = _parse(client, budget, models.judge, SELF_CONTAINED_INSTRUCTIONS, f"<질문>\n{question}\n</질문>",
               SelfContained, max_out=SELF_CONTAINED_MAX_OUT)
    return v.self_contained, v.reason


def cross_sql(client, budget, models, question, schema):
    v = _parse(client, budget, models.lower, CROSS_INSTRUCTIONS,
               f"<스키마>\n{schema}\n</스키마>\n<용어집>\n{glossary()}\n</용어집>\n<질문>\n{question}\n</질문>",
               CrossSql, max_out=800)
    return v.sql


# --- 비용 추정 --------------------------------------------------------------------------------
# 출력 토큰: 후보 1개 약 350(구조화 출력) + 추론. 입력: 스키마·용어집 문맥. 여유율 1.5.
EST_DRAFT_OUT, EST_JUDGE = 600, (300, 600)   # 자기완결성 판정 출력은 추론 포함(R19)
EST_MARGIN = 1.5


def estimate(cells, schema_chars, models, prices) -> dict:
    from ...config import cost_usd
    ctx = schema_chars + len(glossary()) + len(GEN_INSTRUCTIONS)
    drafts = sum(c.n * OVERSAMPLE for c in cells)
    gen = sum(cost_usd(models.writer, ctx + 400, EST_DRAFT_OUT * c.n * OVERSAMPLE, prices) for c in cells)
    judge = drafts * cost_usd(models.judge, *EST_JUDGE, prices)
    cross = drafts * cost_usd(models.lower, ctx + 200, 300, prices)
    return {"cells": len(cells), "drafts": drafts, "calls": len(cells) + 2 * drafts,
            "cost_usd": round((gen + judge + cross) * EST_MARGIN, 4),
            "by_stage": {"생성": round(gen * EST_MARGIN, 4), "자기완결성": round(judge * EST_MARGIN, 4),
                         "교차 SQL": round(cross * EST_MARGIN, 4)}}


# --- 파이프라인 -------------------------------------------------------------------------------
def to_task(cell: Cell, cid: str, d: SqlDraft, models: Models) -> dict:
    from .tags import derive_tags
    views = derive_tags(d.gold_sql)["views"]
    tags = {"cell": cell.id, "focus": d.focus}
    if cell.pattern:
        tags["pattern"] = cell.pattern
    raw = {"id": cid, "version": 2, "type": cell.type, "question": d.question.strip(), "gold_sql": d.gold_sql.strip(),
           "compare": cell.compare, "tolerance": 0.0, "expect": EXPECT_SQL, "difficulty": d.difficulty, "tags": tags,
           "columns": {"key": d.key_columns, "measure": d.measure_columns}, "answerable": True,
           "lineage": {k: v for k, v in {"domain": _domain_for(views)}.items() if v},
           "provenance": {"source": "generated", "writer": models.writer, "judge": models.judge,
                          "cross": models.lower, "sample_version": SAMPLE_VERSION}}
    if cell.type == "순위":
        raw["ties"] = "reject"
    if cell.pattern == "topk":
        raw["top_k"] = 3
    if cell.pattern == "ratio":
        raw["tolerance"] = RATIO_TOLERANCE
    return _dump(Task.model_validate(raw))


def review_one(cand: Candidate, checker, client, budget, models, schema):
    """검수1~3. 오류가 있으면 rejected, 사람이 볼 사유가 있으면 review, 없으면 ready."""
    issues, gold = checker.check_task(cand.task)
    errors = [i for i in issues if i.level == "error"]
    cand.reasons += [f"{i.code}: {i.message}" for i in issues]
    if errors or gold is None:
        cand.status = "rejected"
        return cand
    cand.preview = {"columns": gold["columns"], "rows": gold["rows"][:5], "row_count": len(gold["rows"])}
    cand.task["gold_snapshot"] = {"row_count": len(gold["rows"]), "hash": result_fingerprint(gold, b"golden-v2")}
    ok, why = self_contained(client, budget, models, cand.task["question"])
    if not ok:
        cand.reasons.append(f"self_contained: {why}")
    try:
        cand.cross_sql = cross_sql(client, budget, models, cand.task["question"], schema)
        cross = checker.db.run_readonly(cand.cross_sql, limit=500, timeout_ms=15000)
        tol = cand.task.get("tolerance", 0.0)
        # 채점(same_result(gold, got))과 같은 방향이다. 교차 SQL에 열이 더 있어도 된다.
        agree = same_result(gold, cross, tol)
        if not agree and cand.task["compare"] == "top1" and cross["rows"]:
            agree = cross["rows"][0][0] in {r[0] for r in top_group(gold, tol)}
        if not agree:
            cand.reasons.append("cross_mismatch: 질문만 보고 쓴 SQL의 결과가 정답과 다르다(해석 갈림)")
    except Exception as e:      # 교차 SQL 실행 실패도 사람이 본다
        cand.reasons.append(f"cross_error: {str(e)[:200]}")
    cand.status = "review" if any(not r.startswith(("gate_gap", "duplicate_gold")) for r in cand.reasons) else "ready"
    return cand


def _value_key(preview) -> str:
    """결과 값만으로 만든 중복 판별 키. 컬럼 별칭이 달라도 값이 같으면 같은 결과다.
    후보 파일에는 앞 5행(preview)만 있으므로 행 수와 그 행들로 비교한다."""
    rows = sorted(json.dumps(r, ensure_ascii=False, default=str) for r in preview["rows"])
    return json.dumps([preview["row_count"], rows], ensure_ascii=False)


def shortfall(cands, cells=CELLS) -> list[Cell]:
    """승인된 후보를 빼고 칸별로 더 필요한 수만큼의 칸. 채울 조합(focus)은 아직 승인된 문항이 없는 것만 남긴다."""
    from dataclasses import replace
    out = []
    for cell in cells:
        approved = [c for c in cands if c.cell == cell.id and c.decision == "approve" and c.status != "rejected"]
        if len(approved) < cell.n:
            covered = {c.focus for c in approved}
            focus = tuple(f for f in cell.focus if f not in covered) or cell.focus
            out.append(replace(cell, n=cell.n - len(approved), focus=focus))
    return out


def build(cells, db, client, models: Models, budget: UsageBudget, on_candidate=None, existing=(),
          round_no=1) -> list[Candidate]:
    """existing은 이전 라운드 후보다. 같은 질문·같은 결과를 피하는 데 쓴다. id는 라운드를 앞에 붙여 겹치지 않게 한다."""
    checker, schema = Checker(db), schema_context(db)
    out = []
    seen_q = {" ".join(c.task.get("question", "").split()) for c in existing if c.task}
    seen_result = Counter(_value_key(c.preview) for c in existing
                          if c.status != "rejected" and c.decision != "reject" and c.preview)
    prefix = "g" if round_no == 1 else f"g{round_no}"
    for cell in cells:
        drafts = draft(client, budget, models, cell, cell.n * OVERSAMPLE, schema)
        for i, d in enumerate(drafts, 1):
            cid = f"{prefix}-{cell.id}-{i:02d}"
            try:
                cand = Candidate(cid, cell.id, "review", task=to_task(cell, cid, d, models), intent=d.intent,
                                 focus=d.focus)
            except Exception as e:
                cand = Candidate(cid, cell.id, "rejected", [f"schema: {str(e)[:200]}"], intent=d.intent)
                out.append(cand)
                continue
            key = " ".join(cand.task["question"].split())
            if key in seen_q:
                cand.status, cand.reasons = "rejected", ["duplicate_question: 같은 질문이 이미 있다"]
            else:
                seen_q.add(key)
                review_one(cand, checker, client, budget, models, schema)
                if cand.status != "rejected":
                    key = _value_key(cand.preview)
                    seen_result[key] += 1
                    if seen_result[key] > MAX_SAME_RESULT:
                        cand.status = "rejected"
                        cand.reasons.append("duplicate_gold: 결과 값이 같은 후보가 이미 있다(질문이 사실상 같다)")
            out.append(cand)
            if on_candidate:
                on_candidate(cand)
    return out


# --- 후보 파일, 사람 검수, 확정 ----------------------------------------------------------------
def save_candidates(path, cands):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for c in cands:
            f.write(json.dumps(asdict(c), ensure_ascii=False, default=str) + "\n")


def load_candidates(path) -> list[Candidate]:
    with open(path, encoding="utf-8") as f:
        return [Candidate(**json.loads(line)) for line in f if line.strip()]


def decide(path, ids, decision):
    if decision not in ("approve", "reject", None):
        raise ValueError("decision은 approve 또는 reject다")
    cands, found = load_candidates(path), set()
    for c in cands:
        if c.id in ids:
            if decision == "approve" and c.status == "rejected":
                raise ValueError(f"{c.id}는 자동 검사에서 탈락했다. 정답을 고친 뒤 다시 검사한다")
            c.decision = decision
            found.add(c.id)
    missing = set(ids) - found
    if missing:
        raise ValueError(f"없는 후보: {', '.join(sorted(missing))}")
    save_candidates(path, cands)
    return cands


def _split(tasks):
    """유형·칸마다 dev 30% / test 70%로 층화한다. 정렬은 id 순이라 결정적이다."""
    groups = defaultdict(list)
    for t in tasks:
        groups[(t["type"], (t.get("tags") or {}).get("cell") or (t.get("tags") or {}).get("pattern") or "")].append(t)
    for items in groups.values():
        items.sort(key=lambda t: hashlib.sha256(t["id"].encode()).hexdigest())
        n_dev = math.floor(len(items) * DEV_SHARE + 0.5)
        for i, t in enumerate(items):
            t["split"] = "dev" if i < n_dev else "test"
    return tasks


def _keep_diverse(ok, n):
    """승인 문항이 쿼터보다 많으면 가장 많이 겹친 조합(focus)에서 id가 가장 늦은 것부터 뺀다.
    id 순으로 앞에서 자르면 하나뿐인 조합이 빠질 수 있다(R18에서 agg_join을 8→6으로 줄일 때)."""
    keep = list(ok)
    while len(keep) > n:
        counts = Counter(c.focus for c in keep)
        top = max(counts.values())
        drop = max((c for c in keep if counts[c.focus] == top), key=lambda c: c.id)
        keep.remove(drop)
    return keep


def freeze(cands, manual, cells=CELLS) -> tuple[list[dict], dict]:
    """승인된 후보를 칸별 쿼터만큼(id 순) 고르고 사람이 쓴 문항과 합쳐 split을 나눈다."""
    picked, short = [], {}
    for cell in cells:
        ok = sorted((c for c in cands if c.cell == cell.id and c.decision == "approve" and c.status != "rejected"),
                    key=lambda c: c.id)
        if len(ok) < cell.n:
            short[cell.id] = cell.n - len(ok)
        for c in _keep_diverse(ok, cell.n):
            t = dict(c.task)
            t["id"] = f"{cell.id.replace('_', '-')}-{len([p for p in picked if p['tags']['cell'] == cell.id]) + 1:03d}"
            t["provenance"] = {**t.get("provenance", {}), "candidate": c.id, "reviewed_by": "human",
                               "checks": ["exec", "deterministic", "self_contained", "cross_sql"]}
            picked.append(t)
    tasks = _split(picked + [dict(m) for m in manual])
    ids = [t["id"] for t in tasks]
    dup = [i for i, n in Counter(ids).items() if n > 1]
    if dup:
        raise ValueError(f"id가 겹친다: {dup}")
    return [_dump(Task.model_validate(t)) for t in tasks], short


def recheck(cands, db) -> list[str]:
    """샘플이 바뀐 뒤 탈락하지 않은 후보의 검수1을 다시 돌린다. 정답 결과가 달라졌거나 오류가 생긴 후보를 알린다.
    LLM 검수(자기완결성·교차 SQL)는 질문이 그대로이므로 다시 돌리지 않는다."""
    checker, notes = Checker(db), []
    live = [c for c in cands if c.status != "rejected" and c.decision != "reject"]
    if live and all(any(i.level == "error" and i.code == "exec" for i in checker.check_task(c.task)[0]) for c in live[:3]):
        raise RuntimeError("후보 정답이 모두 실행 오류다. 후보가 아니라 샘플·DB 문제일 가능성이 커서 저장하지 않는다")
    for c in cands:
        if c.status == "rejected" or c.decision == "reject":
            continue
        issues, gold = checker.check_task(c.task)
        errors = [i for i in issues if i.level == "error"]
        if errors or gold is None:
            c.status = "rejected"
            c.reasons += [f"recheck {i.code}: {i.message}" for i in errors] or ["recheck: 실행 결과 없음"]
            notes.append(f"{c.id}: 탈락 ({', '.join(i.code for i in errors)})")
            continue
        snap = {"row_count": len(gold["rows"]), "hash": result_fingerprint(gold, b"golden-v2")}
        if snap != c.task.get("gold_snapshot"):
            notes.append(f"{c.id}: 정답 결과가 바뀌었다 ({c.task.get('gold_snapshot', {}).get('row_count')}행 → {snap['row_count']}행)")
        c.task["gold_snapshot"] = snap
        c.task.setdefault("provenance", {})["sample_version"] = SAMPLE_VERSION
        c.preview = {"columns": gold["columns"], "rows": gold["rows"][:5], "row_count": len(gold["rows"])}
    return notes
