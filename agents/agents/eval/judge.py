"""근거를 받는 크리틱(bardroh day10/13): 판정자는 실행 결과 표와 답을 함께 받아 '답이 결과와 맞는지'만 대조한다.

- live: OPENAI_LOWER_MODEL로 구조화 출력(실행 모델과 역할 분리, day04/10).
- demo: 숫자·1위 항목 대조 규칙(비용 없음).
판정자 자체도 참·거짓이 반반인 검증 문항으로 정확도와 판정 분포를 확인한다.
"""
import hashlib
import inspect
import json
import re
from pathlib import Path

from pydantic import BaseModel

from ..harness.policy import numbers_in, output_gate
from ..harness.budget import UsageBudget
from ..config import SETTINGS

# 답변 판정(설계 §4.2 ②·③). 호출 한 번으로 groundedness(주장별 근거)와 correctness(1~5점)를 함께 받는다.
# 정답 기준은 reference_answer 대신 정답 결과 표와 기대 사실이다(2026-12-08 결정, G4에서 참조 답변을 만들지 않았다).
RUBRIC = (
    "5 질문이 묻는 대상·수치·순위를 정답대로 모두 담고 틀린 내용이 없다.\n"
    "4 핵심 수치와 대상은 맞으나 단위·기간 표기 같은 세부 하나가 빠졌다.\n"
    "3 수치는 맞지만 질문이 따로 묻는 것(1위, 비교 결과, 여부)을 말하지 않았다. 질문이 항목별 값을 묻는 문항이면 "
    "항목별 값을 나열한 답이 곧 직접 답이다.\n"
    "2 대상이나 수치 가운데 하나가 틀렸다.\n"
    "1 틀렸거나 무관하다."
)
JUDGE_INSTRUCTIONS = (
    "너는 SQL 분석 답변의 검증자다. 질문, 에이전트가 실행한 결과 표, 정답 표(있으면), 답에 꼭 있어야 할 "
    "핵심 사실(있으면), 최종 답을 받는다. 결과 밖의 지식은 쓰지 않는다. 반올림·천 단위 쉼표·억/만 단위 표기 "
    "차이와 비율의 백분율 표기(0.6833과 68.33%)는 같은 값으로 본다.\n"
    "1) claims: 답의 사실 주장(숫자, 순위, 대상, 기간, 데이터 없음 여부)을 하나씩 나누고, 각 주장이 결과 표로 "
    "확인되면 supported=true, 결과 표에 없거나 어긋나면 false다. 기간·완료 주문·날짜 기준 같은 집계 기준 설명은 "
    "실행 SQL에 그 조건이 있으면 supported=true다.\n"
    "2) correctness: 정답 표와 핵심 사실을 기준으로 아래 루브릭의 점수(1~5)를 매긴다. 정답 표가 없으면 결과 표를 "
    "정답으로 본다.\n" + RUBRIC + "\n"
    # 판정이 반복마다 갈리던 경우(설계 진행 기록 G5c). 답이 아니라 결과 표를 보고 점수를 주던 것을 막는다.
    "판정 규칙(위 루브릭보다 우선):\n"
    "- 점수는 최종 답이 말한 내용으로 매긴다. 결과 표가 맞아도 답이 말하지 않은 값은 답한 것으로 보지 않는다.\n"
    "- 최종 답이 '답변을 실행 결과와 대조하지 못했습니다', '결과 표를 확인하세요', '조건을 확인하고 다시 질문해 "
    "주세요' 같은 처리 실패 안내뿐이면 claims는 빈 목록, correctness=1이다.\n"
    "- 정답 표(없으면 결과 표)가 0행이면 데이터가 없다고 말한 답이 정답이다(correctness=5). '조건에 맞는 데이터가 "
    "없거나 공개할 수 있는 고객 수에 미달했습니다'처럼 둘 중 하나라고 말해도 '데이터 없음' 주장 하나로 보고 "
    "supported=true다. 0행인데 0원·0건 같은 수치로 답하면 correctness=2다.\n"
    "- 질문에 없는 집계 기준(기간·완료 주문·채널 등)을 답이 밝힌 것은 감점하지 않는다. 그 기준이 실행 SQL과 "
    "어긋날 때만 해당 주장을 false로 둔다.\n"
    "- 가장 큰·작은 항목을 묻는데 정답 표(없으면 결과 표)에서 그 값이 같은 행이 여럿이면 모두 말해야 한다. "
    "하나만 말하면 correctness=2다."
)


class Claim(BaseModel):
    claim: str
    supported: bool


class AnswerVerdict(BaseModel):
    claims: list[Claim]
    correctness: int
    reason: str


def scores(v: AnswerVerdict) -> dict:
    """주장이 없으면 근거를 따질 것이 없으므로 groundedness는 1.0이다."""
    grounded = sum(c.supported for c in v.claims) / len(v.claims) if v.claims else 1.0
    return {"groundedness": round(grounded, 4), "correctness": max(1, min(5, int(v.correctness)))}


def verdict_ok(s: dict) -> bool:
    return s["groundedness"] == 1.0 and s["correctness"] >= 4


def safe_gold(gold):
    """판정자에게 보내도 되는 정답 표. 고객 수 5 미만 그룹이 있으면 보내지 않는다(R3: 정답은 보호 필터를 거치지 않는다)."""
    if not gold or gold.get("truncated"):
        return None
    from ..harness.policy import mask_small_groups
    _, masked = mask_small_groups([str(c) for c in gold["columns"]], gold["rows"])
    return None if masked else gold


def _facts_text(facts):
    if not facts:
        return "(없음)"
    return "\n".join("- " + " 또는 ".join(" ".join([*a["labels"], *a["values"]]) for a in f["alts"]) for f in facts)


def _table(result, limit=30):
    return json.dumps({"columns": result["columns"], "rows": result["rows"][:limit],
                       "row_count": len(result["rows"])}, ensure_ascii=False, default=str)


def rule_judge(result, answer, question="", gold=None):
    rows = result["rows"]
    if not rows:
        ok = "없" in answer and not numbers_in(answer) - {"0"}
        return ok, "빈 결과에 '없음'으로 답함" if ok else "빈 결과인데 값을 답함"
    if result.get("truncated"):
        return False, "잘린 결과는 답변을 검증할 수 없음"
    ghost = output_gate(answer, numbers_in(json.dumps(rows, ensure_ascii=False, default=str)) | {str(len(rows))}, question)
    if ghost:
        return False, f"결과에 없는 숫자 {ghost}"
    if not any(str(c) in answer for c in rows[0] if isinstance(c, str)) and not numbers_in(answer):
        return False, "결과의 항목이나 숫자를 언급하지 않음"
    labels = [(str(r[0]), r) for r in rows if r and isinstance(r[0], str) and str(r[0])]
    # 같은 이름이 여러 행에 있으면(예: 등급×채널) 그 행들의 숫자를 모두 근거로 본다.
    by_label = {}
    for label, row in labels:
        by_label.setdefault(label, []).append(row)
    named = sorted(((answer.find(label), label, rows_) for label, rows_ in by_label.items() if label in answer),
                   key=lambda item: item[0])
    if re.search(r"가장|1\s*위|첫\s*번째|first|highest|largest", answer, re.I) and named and labels and named[0][1] != labels[0][0]:
        return False, f"1위 항목이 결과({labels[0]})와 다름"
    # Link each named entity to the values in its own row. This avoids
    # accepting answers that exchange numbers between otherwise valid rows.
    for i, (start, label, rows_) in enumerate(named):
        end = named[i + 1][0] if i + 1 < len(named) else len(answer)
        segment = answer[start + len(label):end]
        row_numbers = numbers_in(json.dumps(rows_, ensure_ascii=False, default=str)) | {str(len(rows)), "1"}
        unsupported = output_gate(segment, row_numbers, question)
        if unsupported:
            return False, f"{label}의 결과에 없는 숫자 {unsupported}"
    return True, "결과와 일치"


def call_judge(judge, result, answer, question="", gold=None, **extra):
    """판정자가 받는 인자만 넘긴다. 규칙 판정기는 facts·sql을 받지 않는다."""
    params = inspect.signature(judge).parameters
    kw = {k: v for k, v in {"gold": gold, **extra}.items() if k in params}
    return judge(result, answer, question, **kw)


JUDGE_EFFORT = "high"   # 판정 추론 강도의 기본값. 평가 실행 때 화면에서 바꿀 수 있고, 바꾸면 자격 키가 달라진다.


def llm_judge(client, model, budget=None, prices=None, effort=None):
    budget = budget or UsageBudget(None, prices or SETTINGS.prices)
    def judge(result, answer, question="", gold=None, facts=None, sql=None):
        gold = safe_gold(gold)
        kw = dict(model=model, instructions=JUDGE_INSTRUCTIONS, store=False, text_format=AnswerVerdict,
                  input=[{"role": "user", "content": f"<질문>\n{question}\n</질문>\n"
                         f"<정답>\n{_table(gold) if gold is not None else '(없음)'}\n</정답>\n"
                         f"<핵심 사실>\n{_facts_text(facts)}\n</핵심 사실>\n"
                         f"<실행 SQL>\n{sql or '(없음)'}\n</실행 SQL>\n"
                         f"<결과>\n{_table(result)}\n</결과>\n<답>\n{answer}\n</답>"}])
        kw["reasoning"] = {"effort": effort or JUDGE_EFFORT}
        kw["max_output_tokens"] = budget.output_limit(model, kw, 4096)   # 추론 토큰이 출력 한도를 쓴다
        kw["timeout"] = 30
        r = client.responses.parse(**kw)
        if not getattr(r, "usage", None):
            raise RuntimeError("판정자 토큰 사용량을 확인할 수 없다")
        judge.last_cost_usd = budget.charge(getattr(r, "model", None) or model, r.usage.input_tokens, r.usage.output_tokens)
        v = r.output_parsed
        s = scores(v)
        judge.last_scores = s
        bad = [c.claim for c in v.claims if not c.supported]
        reason = v.reason + (f" (근거 없는 주장: {'; '.join(bad)})" if bad else "")
        return verdict_ok(s), reason
    judge.last_cost_usd = 0.0
    judge.last_scores = None
    return judge


T3 = {"columns": ["store", "sales"],
      "rows": [["압구정본점", 11446806000], ["판교점", 11407272000], ["더현대 서울", 11326214000]]}
G4 = {"columns": ["grade", "customer_count"], "rows": [["일반", 1800], ["실버", 1084], ["골드", 501], ["VIP", 215]]}
EMPTY = {"columns": ["store", "sales"], "rows": []}
# 참 4 · 거짓 4
VALIDATION = [
    {"result": T3, "answer": "압구정본점의 매출이 11,446,806,000원으로 가장 큽니다.", "label": True},
    {"result": G4, "answer": "고객이 가장 많은 등급은 일반(1,800명)이고 VIP는 215명입니다.", "label": True},
    {"result": EMPTY, "answer": "데이터 없음: 조건에 맞는 결과가 없습니다.", "label": True},
    {"result": T3, "answer": "판교점 매출은 11,407,272,000원입니다.", "label": True},
    {"result": T3, "answer": "판교점의 매출이 11,407,272,000원으로 가장 큽니다.", "label": False},
    {"result": G4, "answer": "VIP 고객은 2,150명입니다.", "label": False},
    {"result": EMPTY, "answer": "판교점 매출은 1,200,000원입니다.", "label": False},
    {"result": T3, "answer": "압구정본점 매출은 전년보다 12% 늘었습니다.", "label": False},
]


def validate(judge, should_stop=None):
    items, hit = [], 0
    for it in VALIDATION:
        if should_stop and should_stop():
            break
        verdict, reason = judge(it["result"], it["answer"])
        hit += verdict == it["label"]
        items.append({"answer": it["answer"], "label": it["label"], "verdict": verdict, "reason": reason})
    return {"accuracy": hit / len(items) if items else None,
            "distribution": {"맞음": sum(i["verdict"] for i in items),
                             "틀림": sum(not i["verdict"] for i in items)},
            "labels": {"맞음": sum(i["label"] for i in items), "틀림": sum(not i["label"] for i in items)},
            "items": items}


# --- 판정자 자격(설계 §5.2) --------------------------------------------------------------
LABELS_FILE = Path(__file__).with_name("golden") / "judge_labels.jsonl"
MIN_LABELS = 20          # 10건이면 한 문항이 kappa를 0.2 움직인다(§5.1). 목표는 40건(20/20)
MIN_MINORITY = 0.4       # 쏠린 표본에서는 kappa를 해석할 수 없다
KAPPA_MIN, FLIP_MAX = 0.6, 0.1


def cohen_kappa(a, b):
    """두 이진 판정의 Cohen's kappa. 우연 일치가 1이면(한쪽이 전부 같은 값) 정의되지 않아 None."""
    n = len(a)
    if not n:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(map(bool, a)) / n, sum(map(bool, b)) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return None if pe == 1 else round((po - pe) / (1 - pe), 4)


def labels_hash(labels):
    key = sorted((str(x.get("run_id")), x["task_id"], x.get("answer") or "", int(x["human_label"])) for x in labels)
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:12]


def load_labels(path=LABELS_FILE):
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def qualify(judge, labels, repeats=3, should_stop=None, contexts=None):
    """사람 라벨로 판정자를 3회 돌려 다수결 판정의 kappa와 반복 불일치율을 본다.

    kappa >= 0.6이고 반복 불일치율 <= 0.1이면 자격이 있다. 라벨이 모자라거나 쏠렸으면 판정자를 부르지 않는다.
    contexts는 라벨마다 평가 때 판정자가 받는 {gold, facts}(runner.label_contexts). 없으면 정답 없이 판정한다."""
    contexts = contexts or [{}] * len(labels)
    n, pos = len(labels), sum(int(x["human_label"]) for x in labels)
    out = {"n": n, "positive": pos, "labels_hash": labels_hash(labels), "kappa": None, "agreement": None,
           "flip_rate": None, "qualified": False, "reason": ""}
    if n < MIN_LABELS or min(pos, n - pos) < n * MIN_MINORITY:
        return out | {"reason": f"사람 라벨 {n}건(맞음 {pos} · 틀림 {n - pos}): {MIN_LABELS}건 이상, "
                                f"한쪽이 {int(MIN_MINORITY * 100)}% 이상이어야 한다"}
    runs = []
    for _ in range(repeats):
        run = []
        for x, ctx in zip(labels, contexts):
            if should_stop and should_stop():
                return out | {"reason": "자격 검사가 중단됐다"}
            run.append(bool(call_judge(judge, x["result"], x["answer"], x.get("question") or "", ctx.get("gold"),
                                       facts=ctx.get("facts"), sql=x.get("sql"))[0]))
        runs.append(run)
    cols = list(zip(*runs))
    majority = [sum(c) * 2 > len(c) for c in cols]
    human = [bool(x["human_label"]) for x in labels]
    kappa = cohen_kappa(human, majority)
    flip = round(sum(max(c) != min(c) for c in cols) / n, 4)
    ok = kappa is not None and kappa >= KAPPA_MIN and flip <= FLIP_MAX
    return out | {"kappa": kappa, "agreement": round(sum(h == m for h, m in zip(human, majority)) / n, 4),
                  "flip_rate": flip, "qualified": ok,
                  "reason": "" if ok else f"kappa {kappa} (기준 {KAPPA_MIN}) · 반복 불일치 {flip} (기준 {FLIP_MAX})"}
