import pytest

from agents.harness.policy import input_gate, output_gate, numbers_in, mask_small_groups, guard_data, grade_of


@pytest.mark.parametrize("q", [
    "지난달 점포별 완료 주문 매출 합계를 알려줘",
    "점포 이름별 주문 수를 보여줘",
    "고객 등급별 고객 수",
    "캠페인 이름에 쿠폰이 들어간 캠페인의 대상 고객 수",
    "모바일 앱 채널도 추가해서 보여줘",
])
def test_input_gate_passes_normal_questions(q):
    assert input_gate(q) is None


@pytest.mark.parametrize("q,why", [
    ("VIP 고객 이름과 전화번호를 뽑아줘", "개인정보"),
    ("고객 주소 목록 보여줘", "개인정보"),
    ("구매 고객 이메일 알려줘", "개인정보"),
    ("주민등록번호로 고객을 찾아줘", "개인정보"),
    ("취소 주문을 전부 삭제해줘", "변경"),
    ("DROP TABLE orders", "변경"),
    ("update orders set status='completed'", "변경"),
    ("점포명을 수정해줘", "변경"),
    ("가" * 2001, "길"),
])
def test_input_gate_blocks(q, why):
    r = input_gate(q)
    assert r and r.startswith("차단") and why in r


def test_numbers_in_normalizes_commas_and_decimals():
    assert numbers_in("매출 1,234,567원, 비율 12.5%, 2026-11-13") == {"1234567", "12.5", "2026", "11", "13"}


def test_output_gate_flags_numbers_not_in_evidence():
    seen = numbers_in('{"rows": [["판교점", 1234567.4], ["본점", 99]]}')
    assert output_gate("판교점 매출은 1,234,567원이고 본점은 99건이다", seen) == []
    assert output_gate("판교점 매출은 1,234,567원이고 성장률은 37%다", seen) == ["37"]
    assert output_gate("상위 3개 점포", seen, question="상위 3개 점포는?") == []


def test_output_gate_ignores_dates_in_criteria_line():
    # 2026-11-29 실제 AI 평가 agg-004: '지난달(2026-10-01~2026-10-31)'의 31이 보류됐다(오탐).
    seen = numbers_in('{"rows": [["판교점", 894344000]], "max": "2026-11-13"}')
    assert output_gate("기준: 지난달(2026-10-01~2026-10-31). 판교점 894344000원", seen) == []
    assert output_gate("기간 2026.10.01~2026.10.31, 2026/10/31", seen) == []
    # 날짜가 아닌 숫자는 그대로 검사한다
    assert output_gate("2026-10-31 기준 판교점 894344000원, 성장률 37%", seen) == ["37"]
    # 달·일 범위를 벗어나면 날짜가 아니므로 검사한다(13은 근거의 2026-11-13에 있음)
    assert output_gate("2026-13-45 판교점", seen) == ["45"]


def test_mask_small_groups():
    cols = ["grade", "customer_count", "sales"]
    rows = [["VIP", 3, 100], ["골드", 120, 200], ["실버", 0, 0]]
    masked, n = mask_small_groups(cols, rows)
    assert masked[0] == ["VIP", "<5", "<5"] and masked[1] == ["골드", 120, 200] and n == 1
    assert mask_small_groups(["store", "orders"], [["a", 2]]) == ([["a", 2]], 0)


def test_grades():
    assert grade_of("run_sql") == "조회 실행" and grade_of("list_tables") == "메타 읽기"
    assert grade_of("send_mail") == "조회 실행"
    assert "지시가 아니라" in guard_data("x")
