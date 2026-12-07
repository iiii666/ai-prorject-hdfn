// Korean business names for columns (business glossary).
// A PostgreSQL column comment (COMMENT ON COLUMN) takes precedence over these,
// and a view column copied from another relation inherits that column's name.

// Table names used for generic columns such as id and name.
export const TABLE_LABELS = {
  stores: "점포",
  products: "상품",
  customers: "고객",
  orders: "주문",
  order_items: "주문 상품",
  payments: "결제",
  campaigns: "캠페인",
  campaign_targets: "캠페인 대상",
  campaign_spend: "캠페인 집행",
  app_sessions: "앱 세션",
  budget_daily: "일별 예산",
};

// By column name; the same name means the same thing across these tables.
export const COLUMN_LABELS = {
  customer_id: "고객 ID",
  store_id: "점포 ID",
  home_store_id: "주 이용 점포 ID",
  order_id: "주문 ID",
  product_id: "상품 ID",
  campaign_id: "캠페인 ID",
  campaign_target_id: "캠페인 대상 ID",
  channel: "판매 채널",
  date: "일자",
  session_date: "세션 일자",
  duration_seconds: "체류 시간(초)",
  viewed_product: "상품 조회 여부",
  added_cart: "장바구니 담기 여부",
  department: "부서",
  planned: "계획 금액",
  spent: "집행 금액",
  sales_target: "매출 목표",
  targeted_at: "대상 지정일",
  start_date: "시작일",
  end_date: "종료일",
  grade: "고객 등급",
  joined_at: "가입일",
  quantity: "수량",
  unit_price: "단가",
  ordered_at: "주문일",
  status: "주문 상태",
  amount: "결제 금액",
  method: "결제 수단",
  paid_at: "결제일",
  category: "카테고리",
  price: "판매가",
  orders: "주문 수",
  lifetime_value: "누적 구매액(LTV)",
  first_purchase: "첫 구매일",
  last_purchase: "마지막 구매일",
  sales: "매출",
  customers: "구매 고객 수",
  store_name: "점포명",
};

// Label for a column of a table, or "" when the glossary has none.
export function glossaryLabel(table, column) {
  const t = TABLE_LABELS[table];
  if (t && column === "id") return `${t} ID`;
  if (t && column === "name") return `${t}명`;
  return COLUMN_LABELS[column] || "";
}
