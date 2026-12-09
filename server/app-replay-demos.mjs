const shippingActions = [
  { at: 0, screen: "home", action: "앱 홈 열기" },
  { at: 4, screen: "home", action: "러닝화 검색 시작", target: "search" },
  { at: 9, screen: "product", action: "포레스트 러너 상세 열기" },
  { at: 15, screen: "product", action: "250 mm 사이즈 선택", target: "options" },
  { at: 20, screen: "cart", action: "상품을 장바구니에 담기", target: "item" },
  { at: 26, screen: "checkout", action: "주문서 열기" },
  { at: 30, screen: "checkout", action: "배송비와 최종 결제 금액 확인", target: "shipping" },
  { at: 39, screen: "cart", action: "결제하지 않고 장바구니로 돌아가기", target: "total" },
  { at: 45, screen: "product", action: "배송·반품 조건 다시 확인", target: "policy" },
  { at: 54, screen: "cart", action: "장바구니 수량과 상품 금액 재확인", target: "item" },
  { at: 60, screen: "cart", action: "주문 연결 없이 세션 종료", target: "exit" },
];
const actions = rows => rows.map(([at, screen, action, target]) => ({ at, screen, action, target }));

export const demoDuration = 60;
export const replayDemos = new Map([
  ["123456", {
    title: "배송비 확인 후 이탈", stage: "cart", focus: "shipping",
    observation: "시연 경로에서 배송비를 확인한 뒤 장바구니로 돌아갔고, 상품 상세의 배송·반품 조건을 다시 열었어요.",
    hypothesis: "추가 비용이나 반품 조건을 확인한 뒤 구매를 보류했을 가능성이 있어요.",
    experiment: "상품 상세에 배송비와 예상 총액을 먼저 표시한 뒤 주문서에서 구매로 이어지는 비율과 장바구니 복귀율을 비교해 보세요.",
    actions: shippingActions,
  }],
  ["123457", {
    title: "쿠폰 적용 조건 불충족", stage: "cart", focus: "coupon-rejected",
    observation: "시연 경로에서 쿠폰을 선택했지만 최소 주문 금액 미달 안내가 나온 뒤 장바구니로 돌아갔어요.",
    hypothesis: "예상한 할인을 받을 수 없어서 구매를 보류했을 가능성이 있어요.",
    experiment: "장바구니 단계에서 적용 가능한 쿠폰과 최소 금액을 먼저 안내하고, 쿠폰 적용 실패율과 구매 전환율을 비교해 보세요.",
    actions: actions([
      [0,"home","앱 홈 열기"], [6,"product","추천 러닝화 상세 열기"],
      [13,"product","사이즈 확인","options"], [20,"cart","장바구니에 담기","item"],
      [25,"checkout","주문서 열기"], [33,"checkout","쿠폰 선택","coupon"],
      [40,"checkout","최소 주문 금액 미달 안내 확인","coupon-rejected"],
      [49,"cart","장바구니 금액 다시 확인","total"], [60,"cart","주문 없이 세션 종료","exit"],
    ]),
  }],
  ["123458", {
    title: "간편결제 옵션 탐색", stage: "cart", focus: "payment",
    observation: "시연 경로에서 주문서의 결제 수단 목록을 열어본 뒤 결제를 시도하지 않고 돌아갔어요.",
    hypothesis: "원하는 간편결제 수단을 찾기 어려웠을 가능성이 있어요.",
    experiment: "주문서에서 사용 가능한 간편결제 수단을 모아 안내하고, 결제 수단 선택률과 주문서에서 구매로 이어지는 비율을 비교해 보세요.",
    actions: actions([
      [0,"home","앱 홈 열기"], [7,"product","상품 상세 열기"],
      [15,"product","사이즈 선택","options"], [22,"cart","장바구니에 담기","item"],
      [28,"checkout","주문서로 이동"], [35,"checkout","결제 수단 펼쳐 보기","payment"],
      [47,"checkout","최종 금액 다시 확인","shipping"],
      [54,"cart","결제를 시도하지 않고 장바구니로 돌아가기"], [60,"cart","주문 없이 세션 종료","exit"],
    ]),
  }],
  ["123459", {
    title: "원하는 사이즈 품절", stage: "product", focus: "stock",
    observation: "시연 경로에서 260 mm 품절 안내를 본 뒤 사이즈와 배송 조건을 다시 확인하고 장바구니에 담지 않았어요.",
    hypothesis: "원하는 사이즈를 고를 수 없어 상품 탐색을 중단했을 가능성이 있어요.",
    experiment: "품절 사이즈 옆에 재입고 알림과 유사 상품을 제안하고, 알림 신청률과 대체 상품 장바구니 진입률을 비교해 보세요.",
    actions: actions([
      [0,"home","앱 홈 열기"], [8,"home","러닝화 검색","search"],
      [15,"product","러닝화 상세 열기"], [23,"product","사이즈 옵션 열기","options"],
      [30,"product","260 mm 품절 안내 확인","stock"], [42,"product","배송·반품 조건 확인","policy"],
      [51,"product","260 mm 재고 재확인","stock"], [60,"product","장바구니에 담지 않고 종료","exit"],
    ]),
  }],
  ["123460", {
    title: "검색 결과 없음", stage: "home", focus: "search-empty",
    observation: "시연 경로에서 검색어를 입력하고 고쳐 검색했지만 결과가 없어 상품 상세를 열지 않았어요.",
    hypothesis: "검색어와 상품명 표현이 달라 원하는 상품을 찾지 못했을 가능성이 있어요.",
    experiment: "검색 결과가 없을 때 유사 검색어와 인기 상품을 제안하고, 검색 후 상품 상세 진입률을 비교해 보세요.",
    actions: actions([
      [0,"home","앱 홈 열기"], [7,"home","검색창 열기","search"],
      [15,"home","포레스트 운동화 검색","search"],
      [23,"home","검색 결과 없음 확인","search-empty"],
      [36,"home","검색어를 고쳐 다시 검색","search"],
      [45,"home","다시 검색 결과 없음 확인","search-empty"],
      [60,"home","상품을 열지 않고 종료","exit"],
    ]),
  }],
]);

export function demoTimeline(scenario) {
  return scenario.actions.map((action, index, events) => ({
    ...action, duration: (events[index + 1]?.at ?? demoDuration) - action.at,
  }));
}
