"""억·만 단위 환산(§11 R4): 출력 게이트, fact_recall, 규칙 판정기가 같은 함수를 쓴다."""
import pytest

from agents.harness.policy import amounts_in, output_gate
from agents.eval.judge import rule_judge


@pytest.mark.parametrize("text,value,step", [
    ("114억 4,680만 6천원", 11446806000, 1000), ("960만원", 9600000, 10000), ("약 1.2억 원", 120000000, 10000000),
    ("2천만 원", 20000000, 10000000), ("1억 2천만원", 120000000, 10000000), ("1조 원", 10 ** 12, 10 ** 12),
])
def test_amounts_in(text, value, step):
    [a] = amounts_in(text)
    assert a.value == value and a.step == step


@pytest.mark.parametrize("text", ["3,500원", "판교점만 보여 줘", "5건, 3개월 만에", "2025년 3월"])
def test_plain_text_has_no_unit_amount(text):
    assert amounts_in(text) == []


@pytest.mark.parametrize("answer,held", [
    ("매출은 114억 원입니다", []), ("114억 4,680만 원", []), ("약 114.5억", []), ("11,446,806,000원", []),
    ("115억 원", ["115억"]), ("1조 원", ["1조"]), ("114억 원, 12건", ["12"]),
])
def test_output_gate_accepts_rounded_unit_amounts(answer, held):
    assert output_gate(answer, {"11446806000"}) == held


def test_output_gate_allows_amounts_from_the_question():
    assert output_gate("목표 5억 원 대비 114억", {"11446806000"}, "목표 5억 원과 비교해 줘") == []


def test_rule_judge_uses_unit_amounts():
    res = {"columns": ["store", "sales"], "rows": [["압구정본점", 11446806000], ["판교점", 11407272000]]}
    assert rule_judge(res, "압구정본점 114억 원, 판교점 114억 원입니다.")[0]
    assert not rule_judge(res, "압구정본점 114억 원, 판교점 120억 원입니다.")[0]
