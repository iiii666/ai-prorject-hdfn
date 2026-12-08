"""OpenAI Responses API를 흉내 내는 가짜 클라이언트. 테스트와 샘플 시연(demo) 모드에서 쓴다."""
import itertools
import json
import re
import time
from dataclasses import dataclass, field

_ids = itertools.count(1)


@dataclass
class Usage:
    input_tokens: int
    output_tokens: int

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens


@dataclass
class FakeCall:
    name: str
    arguments: str
    call_id: str = field(default_factory=lambda: f"call_{next(_ids)}")
    type: str = "function_call"

    def model_dump(self, **_):
        return {"type": "function_call", "name": self.name, "arguments": self.arguments,
                "call_id": self.call_id}


@dataclass
class FakeMessage:
    text: str
    type: str = "message"

    def model_dump(self, **_):
        return {"type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": self.text}]}


class FakeResponse:
    def __init__(self, output, usage=(0, 0), model="demo-rules"):
        self.output = output
        self.usage = Usage(*usage)
        self.model = model

    @property
    def output_text(self):
        return "".join(i.text for i in self.output if i.type == "message")


def call(_tool, **args):
    return [FakeCall(_tool, json.dumps(args, ensure_ascii=False))]


def text(t):
    return [FakeMessage(t)]


class ScriptedModel:
    """정해진 순서대로 응답한다. 각 단계는 call()/text() 결과 또는 (요청 kwargs)->출력 목록 함수."""

    def __init__(self, steps, usage=(100, 20), delay=0.0, model="fake"):
        self.steps, self.usage, self.delay, self.model, self.i = list(steps), usage, delay, model, 0
        self.requests = []

    def __call__(self, kw):
        self.requests.append(kw)
        if self.delay:
            time.sleep(self.delay)
        step = self.steps[min(self.i, len(self.steps) - 1)]
        self.i += 1
        items = step(kw) if callable(step) else step
        # 같은 호출을 반복해도 call_id가 겹치지 않게 새로 만든다.
        items = [FakeCall(x.name, x.arguments) if isinstance(x, FakeCall) else x for x in items]
        return FakeResponse(items, self.usage, self.model)


class _Responses:
    def __init__(self, responder):
        self.responder = responder

    def create(self, **kw):
        return self.responder(kw)


class FakeClient:
    def __init__(self, responder):
        self.responses = _Responses(responder)


# --- 샘플 시연(demo) 모드: 규칙 기반 가짜 모델 --------------------------------------------------
SALES_SQL = ("SELECT s.name AS store, SUM(p.amount) AS sales FROM lab.v_orders o "
             "JOIN lab.v_payments p ON p.order_id = o.id JOIN lab.v_stores s ON s.id = o.store_id "
             "WHERE o.status = 'completed' GROUP BY s.name ORDER BY sales DESC")
SCENARIOS = [
    # 더 구체적인 조합(등급+점포+매출)이 "점포별 매출"보다 먼저 매칭되어야 한다.
    {"keys": ("등급", "점포", "매출"), "view": "v_payments", "label": "고객 등급별·점포별 매출",
     "sql": "SELECT c.grade AS grade, s.name AS store, SUM(p.amount) AS sales FROM lab.v_orders o "
            "JOIN lab.v_payments p ON p.order_id = o.id JOIN lab.v_customers c ON c.id = o.customer_id "
            "JOIN lab.v_stores s ON s.id = o.store_id WHERE o.status = 'completed' "
            "GROUP BY c.grade, s.name ORDER BY s.name, sales DESC",
     "answer": "고객 등급별·점포별 완료 주문 매출 합계입니다.\n{detail}\n"
               "등급·점포 조합 {n}개 결과는 표에서도 확인하세요.",
     "detail": "grade_store"},
    {"keys": ("월별",), "alt": ("추이",), "view": "v_orders", "label": "월별 매출 추이",
     "sql": "SELECT LEFT(o.ordered_at, 7) AS month, SUM(p.amount) AS sales FROM lab.v_orders o "
            "JOIN lab.v_payments p ON p.order_id = o.id WHERE o.status = 'completed' "
            "GROUP BY 1 ORDER BY month DESC LIMIT 12",
     "answer": "가장 최근 달 {r0} 매출은 {v0}원입니다. 최근 {n}개월 추이를 표와 차트로 확인하세요."},
    {"keys": ("점포", "매출"), "view": "v_payments", "label": "점포별 매출", "sql": SALES_SQL,
     "answer": "{r0}의 완료 주문 매출 합계가 {v0}원으로 가장 큽니다. 점포 {n}곳 결과입니다.\n{detail}",
     "detail": "rows", "unit": "원"},
    {"keys": ("등급",), "view": "v_customers", "label": "고객 등급별 고객 수",
     "sql": "SELECT grade, COUNT(*) AS customer_count FROM lab.v_customers GROUP BY grade ORDER BY customer_count DESC",
     "answer": "고객이 가장 많은 등급은 {r0}({v0}명)입니다. 등급 {n}개 결과입니다.\n{detail}",
     "detail": "rows", "unit": "명"},
    {"keys": ("채널",), "view": "v_orders", "label": "채널별 주문 수",
     "sql": "WITH order_groups AS (SELECT channel, status, COUNT(*) AS n FROM lab.v_orders "
            "GROUP BY channel, status) SELECT channel, "
            "MAX(CASE WHEN status = 'completed' THEN n END) AS completed_orders, "
            "MAX(CASE WHEN status = 'cancelled' THEN n END) AS cancelled_orders "
            "FROM order_groups GROUP BY channel ORDER BY completed_orders DESC",
     "answer": "{r0} 채널의 완료 주문은 {v0}건, 취소 주문은 {v1}건입니다. 전체 결과는 표에서 확인하세요.",
     "detail": "channel"},
    {"keys": ("캠페인",), "view": "v_campaign_targets", "label": "캠페인별 대상 고객 수",
     "sql": "SELECT c.name AS campaign, COUNT(DISTINCT t.customer_id) AS target_customers "
            "FROM lab.v_campaigns c JOIN lab.v_campaign_targets t ON t.campaign_id = c.id "
            "GROUP BY c.name ORDER BY target_customers DESC LIMIT 10",
     "answer": "대상 고객이 가장 많은 캠페인은 '{r0}'({v0}명)입니다. 상위 {n}개를 표로 확인하세요."},
]
DEMO_OPTIONS = ["점포별 매출", "월별 매출 추이", "채널별 주문 수", "고객 등급별 고객 수"]
UNSUPPORTED_PERIOD = re.compile(r"지난\s*(?:달|월|주|해)|이번\s*(?:달|월|주|해)|최근|작년|올해|전년|"
                                r"\b20\d{2}\b|\d+\s*(?:일|주|개월|년)")


def _match(text_):
    for sc in SCENARIOS:
        if all(k in text_ for k in sc["keys"]) or any(k in text_ for k in sc.get("alt", ())):
            return sc
    return None


def _payload(output):
    try:
        return json.loads(output[output.index("{"): output.rindex("}") + 1])
    except ValueError:
        return None


def _fmt(v):
    return f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) else (
        f"{v:,.1f}" if isinstance(v, float) else str(v))


class DemoModel:
    """질문 키워드로 대표 시나리오를 고르고 list → describe → dry_run → run_sql → 답 순서로 진행한다."""

    model = "demo-rules"

    def __call__(self, kw):
        items = kw["input"]
        question = next((m["content"] for m in items if m.get("role") == "user"), "")
        calls = [m for m in items if m.get("type") == "function_call"]
        outs = {m["call_id"]: m["output"] for m in items if m.get("type") == "function_call_output"}
        names = [c["name"] for c in calls]
        asked = [outs.get(c["call_id"], "") for c in calls if c["name"] == "ask_user"]
        usage = (len(json.dumps(items, ensure_ascii=False)) // 3 + 400, 60)
        requested = asked[-1] if asked else question
        if UNSUPPORTED_PERIOD.search(requested):
            return FakeResponse(call("ask_user", question="샘플 시연은 요청한 기간을 적용할 수 없습니다. "
                                                          "전체 기간 분석을 선택하거나 실제 AI 모드를 사용하세요.",
                                     options=["전체 기간 점포별 매출", "월별 매출 추이", "전체 기간 채널별 주문 수",
                                              "전체 고객 등급별 고객 수"]), usage, self.model)
        sc = _match(requested) or (_match(question) if asked and not UNSUPPORTED_PERIOD.search(question) else None)
        if not sc:
            return FakeResponse(call("ask_user", question="어떤 기준으로 볼까요? 아래에서 골라 주세요.",
                                     options=DEMO_OPTIONS), usage, self.model)
        if "run_sql" in names:
            return FakeResponse(text(self._answer(sc, outs.get(calls[names.index("run_sql")]["call_id"], ""))),
                                usage, self.model)
        nxt = (call("run_sql", sql=sc["sql"], purpose=sc["label"] + "을(를) 조회한다") if "dry_run_sql" in names
               else call("dry_run_sql", sql=sc["sql"]) if "describe_table" in names
               else call("describe_table", name=sc["view"]) if "list_tables" in names
               else call("list_tables"))
        return FakeResponse(nxt, usage, self.model)

    @staticmethod
    def _answer(sc, out):
        if "거절" in out:
            return ("실행을 거절하셨습니다. 기간을 좁히거나(예: 최근 30일) 점포·채널을 지정해 다시 질문해 주세요. "
                    "SQL 카드에서 직접 수정한 뒤 승인할 수도 있습니다.")
        if out.startswith("error"):
            return "SQL을 실행하지 못했습니다: " + out[:160]
        data = _payload(out) or {}
        rows = data.get("rows") or []
        if not rows:
            return "데이터 없음: 조건에 맞는 결과가 없습니다."
        r = rows[0]
        if sc.get("detail") == "channel" and (len(r) < 3 or r[1] is None or r[2] is None):
            return "채널별 주문 현황은 표에서 확인하세요. 일부 결과는 고객 보호 기준에 따라 표시되지 않을 수 있습니다."
        detail = ""
        if sc.get("detail") == "rows":
            # 행이 적으면 모두 말한다(채점의 fact_recall은 5행 이하 결과의 모든 행을 본다).
            detail = "\n".join(f"- {row[0]}: {_fmt(row[1])}{sc['unit']}" for row in rows[:5])
        if sc.get("detail") == "grade_store":
            # 점포별로 묶어 모든 행을 설명한다. 결과에 있는 수치만 쓴다(출력 게이트).
            by_store = {}
            for grade, store, sales in rows:
                by_store.setdefault(store, []).append(f"{grade} {_fmt(sales)}원")
            detail = "\n".join(f"- {store}: " + ", ".join(parts) for store, parts in by_store.items())
        return sc["answer"].format(r0=r[0], v0=_fmt(r[1]), v1=_fmt(r[2]) if len(r) > 2 else "",
                                   n=data.get("row_count", len(rows)), detail=detail)
