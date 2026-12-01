"""근거를 받는 크리틱(bardroh day10/13): 판정자는 실행 결과 표와 답을 함께 받아 '답이 결과와 맞는지'만 대조한다.

- live: OPENAI_LOWER_MODEL로 구조화 출력(실행 모델과 역할 분리, day04/10).
- demo: 숫자·1위 항목 대조 규칙(비용 없음).
판정자 자체도 참·거짓이 반반인 검증 문항으로 정확도와 판정 분포를 확인한다.
"""
import json

from pydantic import BaseModel

from ..harness.policy import numbers_in, output_gate

JUDGE_INSTRUCTIONS = (
    "너는 검증자다. <결과>(SQL 실행 결과 표)와 <답>(에이전트의 최종 답)을 받는다. "
    "답의 주장(숫자, 1위 항목, 데이터 없음 여부)이 결과 표와 맞는지만 판정한다. 결과 밖의 지식은 쓰지 않는다. "
    "반올림·천 단위 쉼표·억/만 단위 표기 차이는 같은 값으로 본다. 결과에 없는 숫자나 틀린 1위 항목이 있으면 틀렸다고 판정한다."
)


class Verdict(BaseModel):
    consistent: bool
    reason: str


def _table(result, limit=30):
    return json.dumps({"columns": result["columns"], "rows": result["rows"][:limit],
                       "row_count": len(result["rows"])}, ensure_ascii=False, default=str)


def rule_judge(result, answer):
    rows = result["rows"]
    if not rows:
        ok = "없" in answer and not numbers_in(answer) - {"0"}
        return ok, "빈 결과에 '없음'으로 답함" if ok else "빈 결과인데 값을 답함"
    ghost = output_gate(answer, numbers_in(_table(result)))
    if ghost:
        return False, f"결과에 없는 숫자 {ghost}"
    if not any(str(c) in answer for c in rows[0] if isinstance(c, str)) and not numbers_in(answer):
        return False, "결과의 항목이나 숫자를 언급하지 않음"
    labels = [str(r[0]) for r in rows if isinstance(r[0], str)]
    named = [lb for lb in labels if lb in answer]
    if "가장" in answer and named and labels and named[0] != labels[0] and labels[0] not in answer:
        return False, f"1위 항목이 결과({labels[0]})와 다름"
    return True, "결과와 일치"


def llm_judge(client, model):
    def judge(result, answer):
        r = client.responses.parse(
            model=model, instructions=JUDGE_INSTRUCTIONS, store=False, text_format=Verdict,
            input=[{"role": "user", "content": f"<결과>\n{_table(result)}\n</결과>\n<답>\n{answer}\n</답>"}])
        v = r.output_parsed
        return bool(v.consistent), v.reason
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


def validate(judge):
    items, hit = [], 0
    for it in VALIDATION:
        verdict, reason = judge(it["result"], it["answer"])
        hit += verdict == it["label"]
        items.append({"answer": it["answer"], "label": it["label"], "verdict": verdict, "reason": reason})
    return {"accuracy": hit / len(VALIDATION),
            "distribution": {"맞음": sum(i["verdict"] for i in items),
                             "틀림": sum(not i["verdict"] for i in items)},
            "labels": {"맞음": sum(i["label"] for i in VALIDATION), "틀림": sum(not i["label"] for i in VALIDATION)},
            "items": items}
