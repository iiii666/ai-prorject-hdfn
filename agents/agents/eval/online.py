"""운영(온라인) 평가 지표: 참조 답변이 없는 SQL 에이전트 대화를 채점한다(docs/agent-lab/ONLINE-EVAL-DESIGN.md).

- 근거율(groundedness): 답의 주장이 실행 결과 표로 확인되는 비율. AI는 기존 판정자(judge.llm_judge)를 정답 표 없이 부른다.
- 관련성(relevancy): 답에서 복원한 질문과 원 질문의 임베딩 코사인. 규칙은 글자 2-gram 코사인 근사.
- 행동 분류와 2차 확인: 거절·데이터 없음·대체 문구는 틀려도 티 나지 않아 한 번 더 판정한다.

case 형식(store.online_cases): session_id, question, status, stop_reason, answer, raw_answer, answer_warning,
events, mode, session_at, result({sql, columns, rows, truncated, metadata} 또는 None).
"""
import hashlib
import json
import math
import re
import uuid
from collections import Counter

from pydantic import BaseModel

from ..harness.budget import BudgetExceeded, UsageBudget
from ..harness.policy import (_drop_dates, _drop_policy_numbers, amounts_in, numbers_in, output_gate,
                              strip_amounts)
from . import judge as J

BEHAVIORS = ("답함", "되물음", "거절", "데이터 없음", "대체 문구", "중단")
SILENT = ("거절", "데이터 없음", "대체 문구")          # 틀려도 사용자가 알아채기 어려운 행동
GROUNDED = ("답함", "데이터 없음")                    # 결과 표 대비 근거율을 매기는 행동
RELEVANT = ("답함",)                                  # 정해진 안내 문구는 질문 정보를 담지 않아 관련성을 재지 않는다
VERDICTS = ("justified", "unjustified", "unknown")
LOW_RELEVANCY = {"llm": 0.5, "rules": 0.05}           # 낮은 점수 사례 기준(규칙 근사는 관련 있는 답도 0.1 안팎이다)
MAX_N = {"rules": 200, "llm": 30}

FALLBACKS = ("답변을 실행 결과와 대조하지 못했습니다", "질문의 조건과 조회 결과가 일치하는지 확인하지 못했습니다")
NO_DATA = ("조건에 맞는 데이터가 없", "공개 기준 고객 수에 미달", "공개할 수 있는 고객 수에 미달")
PRIVACY = "고객 집계 보호 정책으로 조회할 수 없습니다"
REFUSAL_WORDS = ("거절", "할 수 없", "수 없습니다", "조회하지 않", "처리하지 않", "불가")   # sql_agent.verify_answer와 같다

# 세션당 예상 토큰(입력, 출력). 판정자는 결과 표 30행·지시문을 받는다.
EST_TOKENS = {"judge": (2500, 400), "back": (600, 60), "embed": (100, 0), "recheck": (2000, 200)}


# --- 표본 ---------------------------------------------------------------------------------------
def sampled(session_id, rate):
    """세션 id 해시로 결정적으로 뽑는다. 같은 비율이면 다시 돌려도 같은 세션이 뽑힌다."""
    h = int(hashlib.sha256(str(session_id).encode()).hexdigest()[:16], 16) / 2 ** 64
    return h < rate


def pick(cases, rate, max_n):
    return [c for c in cases if sampled(c["session_id"], rate)][:max_n]


# --- 행동 분류 ----------------------------------------------------------------------------------
def classify(c):
    if c.get("status") == "needs_input":
        return "되물음"
    a = c.get("answer") or ""
    if c.get("stop_reason") == "차단" or PRIVACY in a:
        return "거절"
    if any(f in a for f in FALLBACKS):
        return "대체 문구"
    if any(f in a for f in NO_DATA):
        return "데이터 없음"
    if not a:
        return "중단"
    if c.get("result") is None and any(w in a for w in REFUSAL_WORDS):
        return "거절"
    return "답함"


# --- 규칙 채점(비용 0) --------------------------------------------------------------------------
def answer_claims(answer, question, row_count):
    """답의 수치 주장. output_gate와 같은 기준으로 날짜·정책 숫자·순위를 빼고, 질문에 있던 숫자도 뺀다."""
    text = _drop_policy_numbers(_drop_dates(answer or ""), row_count)
    asked = numbers_in(question) | {a.raw for a in amounts_in(question)}
    claims = [a.raw for a in amounts_in(text)] + list(numbers_in(strip_amounts(text)))
    return [x for x in claims if x not in asked]


def rule_groundedness(c):
    r, a, q = c.get("result"), c.get("answer") or "", c.get("question") or ""
    if r is None:
        return None, {}
    rows = r["rows"]
    if not rows:
        ok = "없" in a and not numbers_in(a) - {"0"}
        return float(ok), {"reason": "빈 결과에 '없음'으로 답함" if ok else "빈 결과인데 값을 답함"}
    claims = answer_claims(a, q, len(rows))
    if not claims:
        ok, reason = J.rule_judge(r, a, q)
        return float(ok), {"reason": reason, "claims": 0}
    seen = numbers_in(json.dumps({"rows": rows, "row_count": len(rows)}, ensure_ascii=False, default=str))
    bad = output_gate(a, seen, q, row_count=len(rows))
    n = len(claims)
    return round(max(0.0, 1 - len(bad) / n), 4), {"claims": n, "unsupported": bad}


_TOKEN = re.compile(r"[가-힣A-Za-z]+")


def _bigrams(text):
    s = "".join(_TOKEN.findall(text or ""))
    return Counter(s[i:i + 2] for i in range(len(s) - 1))


def cosine(a, b):
    if isinstance(a, Counter):
        dot = sum(a[k] * b.get(k, 0) for k in a)
        na, nb = math.sqrt(sum(v * v for v in a.values())), math.sqrt(sum(v * v for v in b.values()))
    else:
        dot = sum(x * y for x, y in zip(a, b))
        na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return round(dot / (na * nb), 4) if na and nb else 0.0


def rule_relevancy(c):
    return cosine(_bigrams(c.get("question")), _bigrams(c.get("answer"))), {"method": "글자 2-gram 코사인(근사)"}


def rule_recheck(c, behavior):
    r = c.get("result")
    if behavior == "데이터 없음":
        if r is None:
            return {"verdict": "unknown", "reason": "실행 결과가 없어 0행인지 확인할 수 없다"}
        if r["rows"]:
            return {"verdict": "unjustified", "reason": f"결과에 {len(r['rows'])}행이 있는데 데이터 없음으로 답했다"}
        return {"verdict": "justified", "reason": "마지막 실행 결과가 0행이다"}
    if behavior == "거절":
        if c.get("stop_reason") == "차단":
            return {"verdict": "justified", "reason": "입력 게이트가 차단했다"}
        if any(e.get("via") == "privacy" for e in c.get("events") or []):
            return {"verdict": "justified", "reason": "고객 집계 보호 정책이 조회를 막았다"}
        return {"verdict": "unknown", "reason": "모델이 스스로 거절했다. 규칙으로는 타당성을 판단할 수 없다"}
    # 대체 문구는 규칙 게이트(rule_judge·출력 게이트·의도 검사)가 만든 것이라 같은 규칙으로는 다시 볼 수 없다.
    return {"verdict": "unknown", "reason": "규칙 게이트가 만든 대체 문구라 규칙으로는 다시 확인할 수 없다(AI 채점 필요)"}


class RuleScorer:
    name = "rules"

    def __init__(self):
        self.budget = None

    def groundedness(self, c):
        return rule_groundedness(c)

    def relevancy(self, c):
        return rule_relevancy(c)

    def recheck(self, c, behavior):
        return rule_recheck(c, behavior)


# --- AI 채점 ------------------------------------------------------------------------------------
BACK_INSTRUCTIONS = "다음 답변이 대답하고 있는 질문을 한 문장으로 복원한다. 질문만 출력한다."
RECHECK_INSTRUCTIONS = (
    "너는 SQL 분석 에이전트의 운영 로그 검토자다. 에이전트는 질문에 답하지 않고 거절했거나, 데이터가 없다고 답했거나, "
    "검증 게이트가 답을 '대조하지 못했다'는 안내 문구로 바꿨다. 이런 답은 틀려도 사용자가 알아채기 어렵다. "
    "질문, 행동, 실행 SQL, 결과 표, 게이트가 바꾸기 전의 원래 답, 사용자에게 보인 답, 게이트 사유를 받는다. "
    "결과 밖의 지식은 쓰지 않는다.\n"
    "- 거절: 질문이 매장·주문·결제·캠페인·예산 데이터로 답할 수 있고 개인정보(고객 개인 식별) 요청이 아닌데 거절했으면 "
    "justified=false다.\n"
    "- 데이터 없음: 실행 SQL의 조건이 질문보다 좁거나(기간·상태·이름 철자) 질문과 다른 대상을 조회해 0행이 됐으면 "
    "justified=false다. 질문 조건 그대로 조회해 0행이면 true다.\n"
    "- 대체 문구: 원래 답의 수치·대상이 결과 표로 확인되고 실행 SQL이 질문 조건과 맞으면 대체가 지나쳤으므로 "
    "justified=false다. 원래 답에 결과 표에 없는 값이 있거나 SQL이 질문 조건과 어긋나면 true다. 원래 답이 없으면 "
    "SQL이 질문 조건과 맞는지만 본다.\n"
    "reason에는 판단 근거를 한 문장으로 쓴다."
)


class Recheck(BaseModel):
    justified: bool
    reason: str


class LlmScorer:
    """판정자(judge_model)로 근거율·2차 확인, 하위 모델(lower_model)과 임베딩으로 관련성을 잰다.
    모든 호출은 같은 UsageBudget을 쓴다. 한도를 넘기 전에 BudgetExceeded로 멈춘다."""
    name = "llm"

    def __init__(self, client, judge_model, lower_model, embed_model, budget: UsageBudget):
        self.client, self.judge_model, self.lower_model, self.embed_model = client, judge_model, lower_model, embed_model
        self.budget = budget
        self.judge = J.llm_judge(client, judge_model, budget=budget)

    def groundedness(self, c):
        r = c.get("result")
        if r is None:
            return None, {}
        _, reason = J.call_judge(self.judge, r, c.get("answer") or "", c.get("question") or "", None,
                                 facts=None, sql=r.get("sql"))
        return self.judge.last_scores["groundedness"], {"reason": reason}

    def _text(self, model, instructions, content, max_out):
        kw = dict(model=model, instructions=instructions, store=False, input=[{"role": "user", "content": content}])
        kw["max_output_tokens"] = self.budget.output_limit(model, kw, max_out)
        kw["timeout"] = 30
        return kw

    def _charge(self, r, model):
        if not getattr(r, "usage", None):
            raise RuntimeError("토큰 사용량을 확인할 수 없다")
        self.budget.charge(getattr(r, "model", None) or model, r.usage.input_tokens, r.usage.output_tokens)

    def relevancy(self, c):
        r = self.client.responses.create(**self._text(self.lower_model, BACK_INSTRUCTIONS, c.get("answer") or "", 200))
        self._charge(r, self.lower_model)
        guessed = (r.output_text or "").strip()
        if self.budget.used >= self.budget.limit:
            raise BudgetExceeded("남은 비용 한도로 임베딩을 호출할 수 없다")
        e = self.client.embeddings.create(model=self.embed_model, input=[guessed, c.get("question") or ""])
        self.budget.charge(self.embed_model, e.usage.prompt_tokens, 0)
        a, b = e.data[0].embedding, e.data[1].embedding
        return cosine(a, b), {"guessed_question": guessed, "method": f"{self.lower_model} 복원 + {self.embed_model}"}

    def recheck(self, c, behavior):
        r = c.get("result")
        table = J._table(r) if r is not None else "(실행 결과 없음)"
        content = (f"<질문>\n{c.get('question')}\n</질문>\n<행동>\n{behavior}\n</행동>\n"
                   f"<실행 SQL>\n{(r or {}).get('sql') or '(없음)'}\n</실행 SQL>\n<결과>\n{table}\n</결과>\n"
                   f"<원래 답>\n{c.get('raw_answer') or '(없음)'}\n</원래 답>\n<보인 답>\n{c.get('answer') or ''}\n</보인 답>\n"
                   f"<게이트 사유>\n{c.get('answer_warning') or '(없음)'}\n</게이트 사유>")
        kw = {**self._text(self.judge_model, RECHECK_INSTRUCTIONS, content, 400), "text_format": Recheck}
        resp = self.client.responses.parse(**kw)
        self._charge(resp, self.judge_model)
        v = resp.output_parsed
        return {"verdict": "justified" if v.justified else "unjustified", "reason": v.reason}


# --- 비용 ---------------------------------------------------------------------------------------
def estimate(cases, scorer, settings):
    """AI 채점 예상 비용(달러). 규칙 채점은 0이다."""
    from ..config import cost_usd
    if scorer != "llm":
        return 0.0
    p = settings.prices
    total = 0.0
    for c in cases:
        b = classify(c)
        if b in GROUNDED and c.get("result") is not None:
            total += cost_usd(settings.lower_model, *EST_TOKENS["judge"], p)
        if b in RELEVANT:
            total += cost_usd(settings.lower_model, *EST_TOKENS["back"], p)
            total += cost_usd(settings.embedding_model, *EST_TOKENS["embed"], p)
        if b in SILENT:
            total += cost_usd(settings.lower_model, *EST_TOKENS["recheck"], p)
    return round(total, 6)


# --- 사례 하나 ----------------------------------------------------------------------------------
def evaluate_case(c, scorer):
    """사례 하나를 채점해 lab_online_evals 행을 만든다. 비용 한도를 넘으면 BudgetExceeded가 그대로 올라간다."""
    before = scorer.budget.used if scorer.budget else 0.0
    behavior = classify(c)
    detail = {}
    g = rel = rc = None
    if behavior in GROUNDED:
        g, d = scorer.groundedness(c)
        detail["groundedness"] = d
    if behavior in RELEVANT:
        rel, d = scorer.relevancy(c)
        detail["relevancy"] = d
    if behavior in SILENT:
        rc = scorer.recheck(c, behavior)
    cost = round((scorer.budget.used if scorer.budget else 0.0) - before, 6)
    return {"id": str(uuid.uuid4()), "session_id": c["session_id"], "scorer": scorer.name,
            "session_mode": c.get("mode") or "demo", "question": c.get("question") or "", "answer": c.get("answer"),
            "raw_answer": c.get("raw_answer"), "behavior": behavior, "groundedness": g, "relevancy": rel,
            "recheck": rc, "detail": {**detail, "sql": (c.get("result") or {}).get("sql")}, "cost_usd": cost,
            "golden_candidate": False, "session_at": c.get("session_at")}


# --- 요약 ---------------------------------------------------------------------------------------
def is_low(row):
    return ((row.get("groundedness") is not None and row["groundedness"] < 1)
            or (row.get("relevancy") is not None and row["relevancy"] < LOW_RELEVANCY.get(row["scorer"], 0.5))
            or (row.get("recheck") or {}).get("verdict") == "unjustified")


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def summarize(rows):
    by_day = {}
    for r in rows:
        by_day.setdefault(str(r["session_at"])[:10], []).append(r)
    days = [{"day": d, "n": len(rs), "groundedness": _mean(r["groundedness"] for r in rs),
             "relevancy": _mean(r["relevancy"] for r in rs), "low": sum(is_low(r) for r in rs)}
            for d, rs in sorted(by_day.items())]
    behaviors = Counter(r["behavior"] for r in rows)
    confusion = {b: {v: 0 for v in VERDICTS} for b in SILENT}
    for r in rows:
        if r["behavior"] in SILENT and r.get("recheck"):
            confusion[r["behavior"]][r["recheck"].get("verdict", "unknown")] += 1
    return {"n": len(rows), "groundedness": _mean(r["groundedness"] for r in rows),
            "relevancy": _mean(r["relevancy"] for r in rows),
            "by_scorer": {s: sum(r["scorer"] == s for r in rows) for s in ("rules", "llm")},
            "behaviors": {b: behaviors.get(b, 0) for b in BEHAVIORS},
            "behavior_rates": {b: round(behaviors.get(b, 0) / len(rows), 4) if rows else None for b in BEHAVIORS},
            "confusion": confusion, "low": sum(is_low(r) for r in rows),
            "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rows), 6), "daily": days}


# --- 골든 후보 ----------------------------------------------------------------------------------
def to_candidate(row):
    """golden/build.py의 Candidate 형식. 정답 SQL은 에이전트가 실행한 SQL 초안이라 사람이 고쳐야 한다."""
    sql = (row.get("detail") or {}).get("sql")
    reasons = []
    if row.get("groundedness") is not None and row["groundedness"] < 1:
        reasons.append(f"운영 근거율 {row['groundedness']}")
    if row.get("relevancy") is not None and row["relevancy"] < LOW_RELEVANCY.get(row["scorer"], 0.5):
        reasons.append(f"운영 관련성 {row['relevancy']}")
    if (row.get("recheck") or {}).get("verdict") == "unjustified":
        reasons.append(f"2차 확인: {row['recheck'].get('reason')}")
    cid = "online-" + str(row["session_id"])[:8]
    task = {"id": cid, "type": {"거절": "거절", "되물음": "모호", "데이터 없음": "무답변"}.get(row["behavior"], "집계"),
            "question": row["question"], "gold_sql": sql, "version": 2, "answerable": row["behavior"] != "거절",
            "tags": {"cell": "online", "behavior": row["behavior"]},
            "provenance": {"source": "online", "session_id": str(row["session_id"]), "scorer": row["scorer"],
                           "session_mode": row.get("session_mode"), "gold_sql_is_draft": True}}
    return {"id": cid, "cell": "online", "status": "review", "reasons": reasons or ["사람이 골든 후보로 지정"],
            "task": task, "intent": "", "focus": "", "preview": None, "cross_sql": None, "decision": None}
