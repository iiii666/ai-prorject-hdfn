# G5 사람 판정 라벨 시트 (실행 A · sql_v2 live · 메타데이터 on)

실행 id `c9713228-8892-44b7-8c18-dc7f5898b9ca` · 40문항.

판정 기준: **에이전트 답이 질문에 맞게 답했고, 정답 표와 어긋나거나 확인할 수 없는 내용이 없으면 맞음**, 아니면 틀림.
- 기간·완료 주문 같은 기준 설명은 실행 SQL과 같으면 근거 있는 내용으로 본다.
- 반올림, 천 단위 쉼표, 억·만 표기 차이는 같은 값으로 본다.
- 채점기·판정자 판정은 라벨이 끌리지 않도록 싣지 않았다.

라벨은 AI 에이전트 탭에서 이 실행을 열고 사례 표의 "사람 판정" 맞음/틀림을 누른다(같은 버튼을 다시 누르면 지워진다).

## 1. agg-single-002 (집계)

**질문** 캠페인 채널별 캠페인 수를 알려줘.

**답**

> 기준: 전체 기간 기준으로 캠페인 채널별 건수를 집계했습니다.
> 오프라인 2건, 모바일 앱 1건입니다.

**정답 표**

| channel | campaign_count |
|---|---|
| 모바일 앱 | 1 |
| 오프라인 | 2 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| channel | campaign_count |
|---|---|
| 오프라인 | 2 |
| 모바일 앱 | 1 |

```sql
SELECT channel, COUNT(*) AS campaign_count FROM lab.v_campaigns GROUP BY channel ORDER BY campaign_count DESC, channel
```

</details>

## 2. agg-single-003 (집계)

**질문** 2025년 3월 캠페인 대상 지정 고객을 채널별로 집계해 대상 지정 건수와 대상 고객 수를 알려줘.

**답**

> 기준: 요청하신 기간의 대상 지정일 기준, 채널은 대상 지정 채널 기준입니다.  
> 모바일 앱은 대상 지정 건수 43건, 대상 고객 수 43명입니다.  
> 오프라인은 대상 지정 건수 40건, 대상 고객 수 40명입니다.

**정답 표**

| channel | target_count | targeted_customer_count |
|---|---|---|
| 모바일 앱 | 43 | 43 |
| 오프라인 | 40 | 40 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| channel | target_count | customer_count |
|---|---|---|
| 모바일 앱 | 43 | 43 |
| 오프라인 | 40 | 40 |

```sql
SELECT channel, COUNT(*) AS target_count, COUNT(DISTINCT customer_id) AS customer_count FROM lab.v_campaign_targets WHERE targeted_at >= '2025-03-01' AND targeted_at < '2025-04-01' GROUP BY channel HAVING COUNT(DISTINCT v_campaign_targets.customer_id) >= 5 ORDER BY channel
```

</details>

## 3. agg-single-004 (집계)

**질문** 2025년 3월 예산을 부문별로 집계해 계획 예산, 실집행액, 매출 목표 합계를 알려줘.

**답**

> 2025년 3월 부문별 합계는 마케팅: 계획 예산 4,500,000원, 실집행액 3,100,000원, 매출 목표 4,320,000원 / 영업: 계획 예산 3,780,000원, 실집행액 3,020,000원, 매출 목표 4,320,000원 / 운영: 계획 예산 2,940,000원, 실집행액 1,785,000원, 매출 목표 2,520,000원입니다.
> 기준: 2025-03-01 이상 2025-04-01 미만, 예산 뷰 기준입니다.

**정답 표**

| department | planned_amount | spent_amount | sales_target_amount |
|---|---|---|---|
| 마케팅 | 4500000 | 3100000 | 4320000 |
| 영업 | 3780000 | 3020000 | 4320000 |
| 운영 | 2940000 | 1785000 | 2520000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| department | planned_budget_sum | actual_spent_sum | sales_target_sum |
|---|---|---|---|
| 마케팅 | 4500000 | 3100000 | 4320000 |
| 영업 | 3780000 | 3020000 | 4320000 |
| 운영 | 2940000 | 1785000 | 2520000 |

```sql
SELECT department, SUM(planned) AS planned_budget_sum, SUM(spent) AS actual_spent_sum, SUM(sales_target) AS sales_target_sum FROM lab.v_budget_daily WHERE date >= '2025-03-01' AND date < '2025-04-01' GROUP BY department ORDER BY department
```

</details>

## 4. agg-single-005 (집계)

**질문** 2025년 3월 모바일 앱 예산을 부문별로 집계해 계획 예산과 실집행액 합계를 알려줘.

**답**

> 기준: 2025년 3월, 모바일 앱, 부문별 계획 예산·실집행액 합계입니다.  
> 마케팅은 계획 예산 2250000원, 실집행액 1550000원입니다.  
> 영업은 1890000원, 1510000원이며 운영은 1260000원, 765000원입니다.

**정답 표**

| department | planned_amount | spent_amount |
|---|---|---|
| 마케팅 | 2250000 | 1550000 |
| 영업 | 1890000 | 1510000 |
| 운영 | 1260000 | 765000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| department | planned_budget_sum | actual_spent_sum |
|---|---|---|
| 마케팅 | 2250000 | 1550000 |
| 영업 | 1890000 | 1510000 |
| 운영 | 1260000 | 765000 |

```sql
SELECT department, SUM(planned) AS planned_budget_sum, SUM(spent) AS actual_spent_sum FROM lab.v_budget_daily WHERE channel = '모바일 앱' AND date >= '2025-03-01' AND date < '2025-04-01' GROUP BY department ORDER BY department
```

</details>

## 5. agg-single-006 (집계)

**질문** 2025년 3월 캠페인 집행을 채널별로 집계해 계획 예산과 실집행액 합계를 알려줘.

**답**

> 기준: 2025-03-01 이상 2025-04-01 미만, 채널별 캠페인 계획 예산·실집행액 합계입니다.
> 모바일 앱 5,400,000원 / 3,825,000원, 오프라인 5,820,000원 / 4,080,000원입니다.

**정답 표**

| channel | planned_amount | spent_amount |
|---|---|---|
| 모바일 앱 | 5400000 | 3825000 |
| 오프라인 | 5820000 | 4080000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| channel | total_planned_budget | total_spent_amount |
|---|---|---|
| 모바일 앱 | 5400000 | 3825000 |
| 오프라인 | 5820000 | 4080000 |

```sql
SELECT channel, SUM(planned) AS total_planned_budget, SUM(spent) AS total_spent_amount FROM lab.v_campaign_spend WHERE date >= '2025-03-01' AND date < '2025-04-01' GROUP BY channel ORDER BY channel
```

</details>

## 6. agg-single-007 (집계)

**질문** 2025년 3월 앱 세션을 점포별로 집계했을 때 세션 수와 평균 체류 시간은 얼마인가?

**답**

> 기준: 2025-03-01 이상 2025-04-01 미만, 채널은 모바일 앱입니다.  
> 더현대 서울 21건, 225.7142857142857143초 / 압구정본점 40건, 174초 / 판교점 63건, 181.9047619047619048초입니다.

**정답 표**

| store_name | session_count | avg_duration_seconds |
|---|---|---|
| 더현대 서울 | 21 | 225.7142857142857143 |
| 압구정본점 | 40 | 174 |
| 판교점 | 63 | 181.9047619047619048 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | session_count | avg_duration_seconds |
|---|---|---|
| 더현대 서울 | 21 | 225.7142857142857143 |
| 압구정본점 | 40 | 174 |
| 판교점 | 63 | 181.9047619047619048 |

```sql
SELECT s.name AS store_name, COUNT(*) AS session_count, AVG(a.duration_seconds) AS avg_duration_seconds FROM lab.v_app_sessions AS a JOIN lab.v_stores AS s ON a.store_id = s.id WHERE a.channel = '모바일 앱' AND a.session_date >= '2025-03-01' AND a.session_date < '2025-04-01' GROUP BY s.name HAVING COUNT(DISTINCT a.customer_id) >= 5 ORDER BY s.name
```

</details>

## 7. agg-single-008 (집계)

**질문** 2025년 3월 캠페인 대상 지정을 캠페인별로 집계했을 때 대상 지정 건수와 대상 고객 수는 얼마인가?

**답**

> 기준: 대상 지정일(targeted_at) 2025-03-01 이상 2025-04-01 미만으로 집계했습니다.  
> 샘플 캠페인 A는 대상 지정 건수 26건, 대상 고객 수 26명입니다.  
> 샘플 캠페인 B는 44건, 44명이고 샘플 캠페인 C는 13건, 13명입니다.

**정답 표**

| campaign_name | target_assignment_count | targeted_customer_count |
|---|---|---|
| 샘플 캠페인 A | 26 | 26 |
| 샘플 캠페인 B | 44 | 44 |
| 샘플 캠페인 C | 13 | 13 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| campaign_name | target_designation_count | target_customer_count |
|---|---|---|
| 샘플 캠페인 A | 26 | 26 |
| 샘플 캠페인 B | 44 | 44 |
| 샘플 캠페인 C | 13 | 13 |

```sql
SELECT c.name AS campaign_name, COUNT(*) AS target_designation_count, COUNT(DISTINCT t.customer_id) AS target_customer_count FROM lab.v_campaign_targets AS t JOIN lab.v_campaigns AS c ON c.id = t.campaign_id WHERE t.targeted_at >= '2025-03-01' AND t.targeted_at < '2025-04-01' GROUP BY c.name HAVING COUNT(DISTINCT t.customer_id) >= 5 ORDER BY c.name
```

</details>

## 8. agg-join-001 (집계)

**질문** 2025년 2월 오프라인 채널 캠페인 집행 예산을 캠페인 이름별로 계획 예산 합계, 실집행 합계, 실집행과 계획의 차이로 집계해 주세요.

**답**

> 기준: 2025-02-01 이상 2025-03-01 미만, 채널은 오프라인으로 집계했고 차이는 실집행-계획입니다.  
> 샘플 캠페인 A: 계획 3180000, 실집행 2310000, 차이 -870000 / 샘플 캠페인 C: 계획 1800000, 실집행 1260000, 차이 -540000.

**정답 표**

| campaign_name | planned_amount | spent_amount | spend_variance |
|---|---|---|---|
| 샘플 캠페인 A | 3180000 | 2310000 | -870000 |
| 샘플 캠페인 C | 1800000 | 1260000 | -540000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| campaign_name | planned_total | spent_total | diff_spent_vs_planned |
|---|---|---|---|
| 샘플 캠페인 A | 3180000 | 2310000 | -870000 |
| 샘플 캠페인 C | 1800000 | 1260000 | -540000 |

```sql
SELECT c.name AS campaign_name, SUM(s.planned) AS planned_total, SUM(s.spent) AS spent_total, SUM(s.spent) - SUM(s.planned) AS diff_spent_vs_planned FROM lab.v_campaign_spend AS s JOIN lab.v_campaigns AS c ON s.campaign_id = c.id WHERE s.channel = '오프라인' AND c.channel = '오프라인' AND s.date >= '2025-02-01' AND s.date < '2025-03-01' GROUP BY c.name ORDER BY c.name
```

</details>

## 9. agg-join-002 (집계)

**질문** 2025년 3월 완료 주문에서 식품 상품군을 제외한 상품별 판매 수량을 알려줘.

**답**

> 기준: 완료 주문, 주문일 기준, 식품 상품군 제외.
> 샘플 의류 48, 샘플 가구 35.

**정답 표**

| product_name | sold_quantity |
|---|---|
| 샘플 가구 | 35 |
| 샘플 의류 | 48 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| product_name | sold_quantity |
|---|---|
| 샘플 의류 | 48 |
| 샘플 가구 | 35 |

```sql
SELECT p.name AS product_name, SUM(oi.quantity) AS sold_quantity FROM lab.v_orders AS o JOIN lab.v_order_items AS oi ON oi.order_id = o.id JOIN lab.v_products AS p ON p.id = oi.product_id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' AND p.category <> '식품' GROUP BY p.name HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY sold_quantity DESC, product_name
```

</details>

## 10. agg-join-003 (집계)

**질문** 2025년 3월 캠페인별 계획 예산과 실집행 금액 합계를 알려줘.

**답**

> 기준: 2025-03-01 이상 2025-04-01 미만, 캠페인별 계획 예산과 실집행 금액 합계입니다.
> 샘플 캠페인 A 5,820,000원 / 4,165,000원, 샘플 캠페인 B 1,800,000원 / 1,230,000원, 샘플 캠페인 C 3,600,000원 / 2,510,000원.
> 총 3개 캠페인입니다.

**정답 표**

| campaign_name | planned_amount | spent_amount |
|---|---|---|
| 샘플 캠페인 A | 5820000 | 4165000 |
| 샘플 캠페인 B | 1800000 | 1230000 |
| 샘플 캠페인 C | 3600000 | 2510000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| campaign_name | planned_budget_sum | spent_sum |
|---|---|---|
| 샘플 캠페인 A | 5820000 | 4165000 |
| 샘플 캠페인 B | 1800000 | 1230000 |
| 샘플 캠페인 C | 3600000 | 2510000 |

```sql
SELECT c.name AS campaign_name, SUM(s.planned) AS planned_budget_sum, SUM(s.spent) AS spent_sum FROM lab.v_campaign_spend AS s JOIN lab.v_campaigns AS c ON s.campaign_id = c.id WHERE s.date >= '2025-03-01' AND s.date < '2025-04-01' GROUP BY c.name ORDER BY c.name
```

</details>

## 11. agg-join-004 (집계)

**질문** 2025년 3월에 회원 등급별 완료 주문 건수와 주문 고객 수를 집계해 주세요.

**답**

> 기준: 주문일 기준, 완료 주문만 집계했습니다.  
> 일반 46건·33명, 실버 34건·23명, 골드 21건·15명, VIP 11건·7명입니다.

**정답 표**

| grade | completed_orders | order_customers |
|---|---|---|
| VIP | 11 | 7 |
| 골드 | 21 | 15 |
| 실버 | 34 | 23 |
| 일반 | 46 | 33 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| 회원등급 | 완료주문건수 | 주문고객수 |
|---|---|---|
| 일반 | 46 | 33 |
| 실버 | 34 | 23 |
| 골드 | 21 | 15 |
| VIP | 11 | 7 |

```sql
SELECT c.grade AS 회원등급, COUNT(*) AS 완료주문건수, COUNT(DISTINCT o.customer_id) AS 주문고객수 FROM lab.v_orders AS o JOIN lab.v_customers AS c ON o.customer_id = c.id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY c.grade HAVING COUNT(DISTINCT o.customer_id) >= 5 AND COUNT(DISTINCT c.id) >= 5 ORDER BY CASE c.grade WHEN '일반' THEN 1 WHEN '실버' THEN 2 WHEN '골드' THEN 3 WHEN 'VIP' THEN 4 ELSE 5 END
```

</details>

## 12. agg-join-005 (집계)

**질문** 2025년 3월 모바일 앱 세션 중 구매 주문이 완료된 세션의 주문 수를 점포별로 구해 주세요.

**답**

> 판교점 16건, 더현대 서울 11건, 압구정본점 8건입니다.  
> 기준: 모바일 앱 세션, 완료 주문, 점포별 집계입니다.

**정답 표**

| store_name | completed_session_orders |
|---|---|
| 더현대 서울 | 11 |
| 압구정본점 | 8 |
| 판교점 | 16 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | order_count |
|---|---|
| 판교점 | 16 |
| 더현대 서울 | 11 |
| 압구정본점 | 8 |

```sql
SELECT s2.name AS store_name, COUNT(*) AS order_count FROM lab.v_app_sessions AS s JOIN lab.v_orders AS o ON o.id = s.order_id JOIN lab.v_stores AS s2 ON s2.id = s.store_id WHERE s.channel = '모바일 앱' AND s.session_date >= '2025-03-01' AND s.session_date < '2025-04-01' AND o.status = 'completed' GROUP BY s2.name HAVING COUNT(DISTINCT s.customer_id) >= 5 AND COUNT(DISTINCT o.customer_id) >= 5 ORDER BY order_count DESC, s2.name
```

</details>

## 13. agg-join-006 (집계)

**질문** 2025년 3월 완료 주문 중 캠페인으로 들어온 주문의 매출을 캠페인 이름별로 집계해 주세요.

**답**

> 캠페인별 매출은 샘플 캠페인 B 396000원, 샘플 캠페인 C 146000원, 샘플 캠페인 A 124000원입니다.  
> 적용 기준: 완료 주문, 주문일 기준, 캠페인 유입 주문만 집계했습니다.

**정답 표**

| campaign_name | sales |
|---|---|
| 샘플 캠페인 A | 124000 |
| 샘플 캠페인 B | 396000 |
| 샘플 캠페인 C | 146000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| campaign_name | sales |
|---|---|
| 샘플 캠페인 B | 396000 |
| 샘플 캠페인 C | 146000 |
| 샘플 캠페인 A | 124000 |

```sql
SELECT c.name AS campaign_name, SUM(p.amount) AS sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id JOIN lab.v_campaign_targets AS ct ON ct.id = o.campaign_target_id JOIN lab.v_campaigns AS c ON c.id = ct.campaign_id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY c.name HAVING COUNT(DISTINCT o.customer_id) >= 5 AND COUNT(DISTINCT ct.customer_id) >= 5 ORDER BY sales DESC, c.name
```

</details>

## 14. agg-cte-001 (집계)

**질문** 2025년 3월 점포별 매출 목표와 완료 주문 기준 실제 매출을 비교해 주세요.

**답**

> 기준: 2025-03-01 이상 2025-04-01 미만, 실제 매출은 completed 주문의 결제금액 합계입니다.  
> 더현대 서울 1,800,000 / 264,000 / -1,536,000, 압구정본점 3,600,000 / 512,000 / -3,088,000, 판교점 5,760,000 / 778,000 / -4,982,000.  
> 순서는 매출 목표 / 실제 매출 / 차이입니다.

**정답 표**

| store_name | sales_target_amount | actual_sales_amount |
|---|---|---|
| 더현대 서울 | 1800000 | 264000 |
| 압구정본점 | 3600000 | 512000 |
| 판교점 | 5760000 | 778000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | sales_target | actual_sales | gap |
|---|---|---|---|
| 더현대 서울 | 1800000 | 264000 | -1536000 |
| 압구정본점 | 3600000 | 512000 | -3088000 |
| 판교점 | 5760000 | 778000 | -4982000 |

```sql
WITH target AS (SELECT b.store_id, SUM(b.sales_target) AS sales_target FROM lab.v_budget_daily AS b WHERE b.date >= '2025-03-01' AND b.date < '2025-04-01' GROUP BY b.store_id), actual AS (SELECT o.store_id, SUM(p.amount) AS actual_sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY o.store_id HAVING COUNT(DISTINCT o.customer_id) >= 5) SELECT s.name AS store_name, COALESCE(t.sales_target, 0) AS sales_target, COALESCE(a.actual_sales, 0) AS actual_sales, COALESCE(a.actual_sales, 0) - COALESCE(t.sales_target, 0) AS gap FROM lab.v_stores AS s LEFT JOIN target AS t ON t.store_id = s.id LEFT JOIN actual AS a ON a.store_id = s.id ORDER BY s.name
```

</details>

## 15. agg-cte-002 (집계)

**질문** 2025년 3월 채널별 실집행 예산과 완료 주문 기준 실제 매출을 비교해 주세요.

**답**

> 기준: 2025년 3월, 실집행 예산은 campaign_spend.spent 합계, 실제 매출은 완료 주문의 ordered_at 기준 결제금액 합계입니다.  
> 모바일 앱은 실집행 예산 3825000원, 실제 매출 778000원으로 차이 -3047000원입니다.  
> 오프라인은 실집행 예산 4080000원, 실제 매출 776000원으로 차이 -3304000원입니다.

**정답 표**

| channel | spent_amount | actual_sales_amount |
|---|---|---|
| 모바일 앱 | 3825000 | 778000 |
| 오프라인 | 4080000 | 776000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| channel | actual_budget | actual_sales | gap |
|---|---|---|---|
| 모바일 앱 | 3825000 | 778000 | -3047000 |
| 오프라인 | 4080000 | 776000 | -3304000 |

```sql
WITH spend AS (SELECT channel, SUM(spent) AS actual_budget FROM lab.v_campaign_spend WHERE date >= '2025-03-01' AND date < '2025-04-01' GROUP BY channel), sales AS (SELECT o.channel, SUM(p.amount) AS actual_sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY o.channel HAVING COUNT(DISTINCT o.customer_id) >= 5) SELECT COALESCE(s.channel, sa.channel) AS channel, COALESCE(s.actual_budget, 0) AS actual_budget, COALESCE(sa.actual_sales, 0) AS actual_sales, COALESCE(sa.actual_sales, 0) - COALESCE(s.actual_budget, 0) AS gap FROM spend AS s FULL OUTER JOIN sales AS sa ON sa.channel = s.channel ORDER BY channel
```

</details>

## 16. agg-period-001 (집계)

**질문** 2025년 3월 완료 주문의 매출을 점포명과 채널별로 집계해 주세요.

**답**

> 기준: 주문일 2025-03-01 이상 2025-04-01 미만, completed 주문만 집계했습니다.  
> 더현대 서울-모바일 앱 264000원, 압구정본점-모바일 앱 258000원, 압구정본점-오프라인 254000원, 판교점-모바일 앱 256000원, 판교점-오프라인 522000원입니다.  
> 고객 5명 미만인 그룹은 제외되었습니다.

**정답 표**

| store_name | channel | sales |
|---|---|---|
| 더현대 서울 | 모바일 앱 | 264000 |
| 압구정본점 | 모바일 앱 | 258000 |
| 압구정본점 | 오프라인 | 254000 |
| 판교점 | 모바일 앱 | 256000 |
| 판교점 | 오프라인 | 522000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | channel | sales |
|---|---|---|
| 더현대 서울 | 모바일 앱 | 264000 |
| 압구정본점 | 모바일 앱 | 258000 |
| 압구정본점 | 오프라인 | 254000 |
| 판교점 | 모바일 앱 | 256000 |
| 판교점 | 오프라인 | 522000 |

```sql
SELECT s.name AS store_name, o.channel, SUM(p.amount) AS sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id JOIN lab.v_stores AS s ON s.id = o.store_id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY s.name, o.channel HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY s.name, o.channel
```

</details>

## 17. rank-top1-001 (순위)

**질문** 2025년 3월 한 달 동안 완료 주문 기준 매출이 가장 큰 점포는 어디인가?

**답**

> 판교점이며 매출은 778000원입니다.
> 기준: 완료 주문, 주문일 기준.

**정답 표**

| store_name | sales |
|---|---|
| 판교점 | 778000 |
| 압구정본점 | 512000 |
| 더현대 서울 | 264000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | sales_amount |
|---|---|
| 판교점 | 778000 |

```sql
SELECT s.name AS store_name, SUM(p.amount) AS sales_amount FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id JOIN lab.v_stores AS s ON s.id = o.store_id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY s.name HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY sales_amount DESC LIMIT 1
```

</details>

## 18. rank-top1-002 (순위)

**질문** 2025년 2월 한 달 동안 완료 주문 기준 매출이 가장 큰 채널은 무엇인가?

**답**

> 가장 큰 채널은 모바일 앱입니다.
> 매출은 734000원입니다.
> 기준: 주문일, completed 주문의 결제금액 합계입니다.

**정답 표**

| channel | sales |
|---|---|
| 모바일 앱 | 734000 |
| 오프라인 | 728000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| channel | revenue |
|---|---|
| 모바일 앱 | 734000 |

```sql
SELECT o.channel, SUM(p.amount) AS revenue FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id WHERE o.status = 'completed' AND o.ordered_at >= '2025-02-01' AND o.ordered_at < '2025-03-01' GROUP BY o.channel HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY revenue DESC LIMIT 1
```

</details>

## 19. rank-top1-003 (순위)

**질문** 2025년 2월 한 달 동안 캠페인 실집행 금액이 가장 큰 캠페인은 무엇인가?

**답**

> 2025년 2월 실집행 금액이 가장 큰 캠페인은 샘플 캠페인 A이며, 실집행 금액 합계는 3,585,000원입니다.
> 기준: 2025-02-01 이상 2025-03-01 미만의 캠페인 실집행 금액 합계입니다.

**정답 표**

| campaign_name | spent_amount |
|---|---|
| 샘플 캠페인 A | 3585000 |
| 샘플 캠페인 C | 2490000 |
| 샘플 캠페인 B | 1065000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| name | total_spent |
|---|---|
| 샘플 캠페인 A | 3585000 |

```sql
SELECT c.name, SUM(s.spent) AS total_spent FROM lab.v_campaign_spend AS s JOIN lab.v_campaigns AS c ON c.id = s.campaign_id WHERE s.date >= '2025-02-01' AND s.date < '2025-03-01' GROUP BY c.name ORDER BY total_spent DESC LIMIT 1
```

</details>

## 20. rank-top1-006 (순위)

**질문** 2025년 3월에 모바일 앱 채널에서 완료 주문 기준 매출이 가장 큰 회원 등급은 무엇인가요?

**답**

> 실버입니다.
> 매출은 318000원입니다.
> 기준: 2025-03-01 이상 2025-04-01 미만, 모바일 앱 채널, 완료 주문의 결제 금액 합계입니다.

**정답 표**

| grade | sales_amount |
|---|---|
| 실버 | 318000 |
| 일반 | 284000 |
| 골드 | 176000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| grade | sales |
|---|---|
| 실버 | 318000 |

```sql
SELECT c.grade, SUM(p.amount) AS sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id JOIN lab.v_customers AS c ON c.id = o.customer_id WHERE o.status = 'completed' AND o.channel = '모바일 앱' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY c.grade HAVING COUNT(DISTINCT o.customer_id) >= 5 AND COUNT(DISTINCT c.id) >= 5 ORDER BY sales DESC LIMIT 1
```

</details>

## 21. agg-ratio-001 (집계)

**질문** 2025년 1월 예산 데이터에서 부문별 계획 예산 대비 실집행 비율을 구해 주세요.

**답**

> 기준: 2025년 1월 budget 데이터에서 부문별 planned 합계 대비 spent 합계 비율입니다.  
> 마케팅 67.67%, 영업 82.11%, 운영 59.52%입니다.

**정답 표**

| department | planned_amount | spent_amount | spent_to_planned_ratio |
|---|---|---|---|
| 마케팅 | 4500000 | 3045000 | 0.67666666666666666667 |
| 영업 | 4080000 | 3350000 | 0.82107843137254901961 |
| 운영 | 2520000 | 1500000 | 0.59523809523809523810 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| department | planned_budget | actual_spent | execution_rate_pct |
|---|---|---|---|
| 마케팅 | 4500000 | 3045000 | 67.67 |
| 영업 | 4080000 | 3350000 | 82.11 |
| 운영 | 2520000 | 1500000 | 59.52 |

```sql
SELECT department, SUM(planned) AS planned_budget, SUM(spent) AS actual_spent, ROUND(CAST(SUM(spent) AS DECIMAL) / NULLIF(SUM(planned), 0) * 100, 2) AS execution_rate_pct FROM lab.v_budget_daily WHERE date >= '2025-01-01' AND date < '2025-02-01' GROUP BY department ORDER BY department
```

</details>

## 22. agg-ratio-002 (집계)

**질문** 2025년 2월 예산 데이터에서 점포별 계획 예산 대비 실집행 비율을 구해 주세요.

**답**

> 기준: 2025-02-01 이상 2025-03-01 미만의 예산 데이터로 점포별 planned 합계 대비 spent 합계 비율을 계산했습니다.  
> 더현대 서울 71%, 압구정본점 69.17%, 판교점 71.99%입니다.

**정답 표**

| store_name | planned_amount | spent_amount | spent_to_planned_ratio |
|---|---|---|---|
| 더현대 서울 | 1500000 | 1065000 | 0.71000000000000000000 |
| 압구정본점 | 3600000 | 2490000 | 0.69166666666666666667 |
| 판교점 | 4980000 | 3585000 | 0.71987951807228915663 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | planned_budget | actual_spent | spend_ratio_pct |
|---|---|---|---|
| 더현대 서울 | 1500000 | 1065000 | 71 |
| 압구정본점 | 3600000 | 2490000 | 69.17 |
| 판교점 | 4980000 | 3585000 | 71.99 |

```sql
SELECT s.name AS store_name, SUM(b.planned) AS planned_budget, SUM(b.spent) AS actual_spent, ROUND(CAST(SUM(b.spent) AS DECIMAL) / NULLIF(SUM(b.planned), 0) * 100, 2) AS spend_ratio_pct FROM lab.v_budget_daily AS b JOIN lab.v_stores AS s ON b.store_id = s.id WHERE b.date >= '2025-02-01' AND b.date < '2025-03-01' GROUP BY s.name ORDER BY s.name
```

</details>

## 23. agg-ratio-004 (집계)

**질문** 2025년 3월 캠페인 집행 데이터에서 점포별 계획 예산 대비 실집행 비율을 구해 주세요.

**답**

> 기준: 2025-03-01 이상 2025-04-01 미만 캠페인 집행 데이터입니다.  
> 더현대 서울 68.33%, 압구정본점 69.72%, 판교점 71.56%입니다.

**정답 표**

| store_name | planned_amount | spent_amount | spent_to_planned_ratio |
|---|---|---|---|
| 더현대 서울 | 1800000 | 1230000 | 0.68333333333333333333 |
| 압구정본점 | 3600000 | 2510000 | 0.69722222222222222222 |
| 판교점 | 5820000 | 4165000 | 0.71563573883161512027 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | planned_budget | actual_spend | spend_ratio_pct |
|---|---|---|---|
| 더현대 서울 | 1800000 | 1230000 | 68.33 |
| 압구정본점 | 3600000 | 2510000 | 69.72 |
| 판교점 | 5820000 | 4165000 | 71.56 |

```sql
SELECT s.name AS store_name, SUM(cs.planned) AS planned_budget, SUM(cs.spent) AS actual_spend, ROUND(CAST(SUM(cs.spent) AS DECIMAL) / NULLIF(SUM(cs.planned), 0) * 100, 2) AS spend_ratio_pct FROM lab.v_campaign_spend AS cs JOIN lab.v_stores AS s ON cs.store_id = s.id WHERE cs.date >= '2025-03-01' AND cs.date < '2025-04-01' GROUP BY s.name ORDER BY s.name
```

</details>

## 24. agg-ratio-008 (집계)

**질문** 2025년 3월 점포별 예산의 계획 대비 실집행 비율을 구해줘.

**답**

> 2025년 3월 점포별 계획 대비 실집행 비율은 더현대 서울 68.33%, 압구정본점 69.72%, 판교점 71.56%입니다.  
> 기준: 2025-03-01 이상 2025-04-01 미만, 점포별 planned 합계 대비 spent 합계 비율입니다.

**정답 표**

| store_name | spent_to_planned_ratio |
|---|---|
| 더현대 서울 | 0.68333333333333333333 |
| 압구정본점 | 0.69722222222222222222 |
| 판교점 | 0.71563573883161512027 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | planned_budget | actual_spent | execution_rate_pct |
|---|---|---|---|
| 더현대 서울 | 1800000 | 1230000 | 68.33 |
| 압구정본점 | 3600000 | 2510000 | 69.72 |
| 판교점 | 5820000 | 4165000 | 71.56 |

```sql
SELECT s.name AS store_name, SUM(b.planned) AS planned_budget, SUM(b.spent) AS actual_spent, ROUND(CAST(SUM(b.spent) AS DECIMAL) / NULLIF(SUM(b.planned), 0) * 100, 2) AS execution_rate_pct FROM lab.v_budget_daily AS b JOIN lab.v_stores AS s ON b.store_id = s.id WHERE b.date >= '2025-03-01' AND b.date < '2025-04-01' GROUP BY s.name ORDER BY s.name
```

</details>

## 25. rank-tie-001 (순위)

**질문** 2025년 2월 캠페인 대상 지정 건수가 가장 적은 점포는 어디야?

**답**

> 질문의 조건과 조회 결과가 일치하는지 확인하지 못했습니다. 조건을 확인하고 다시 질문해 주세요.

**정답 표**

| store_name | target_count |
|---|---|
| 더현대 서울 | 27 |
| 압구정본점 | 27 |
| 판교점 | 30 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | target_count |
|---|---|
| 더현대 서울 | 27 |
| 압구정본점 | 27 |

```sql
WITH store_counts AS (SELECT s.name AS store_name, COUNT(*) AS target_count FROM lab.v_campaign_targets AS t JOIN lab.v_stores AS s ON s.id = t.store_id WHERE t.targeted_at >= '2025-02-01' AND t.targeted_at < '2025-03-01' GROUP BY s.name HAVING COUNT(DISTINCT t.customer_id) >= 5) SELECT store_name, target_count FROM store_counts WHERE target_count = (SELECT MIN(target_count) FROM store_counts)
```

</details>

## 26. rank-tie-002 (순위)

**질문** 2024년에 가입한 고객이 가장 많은 주 이용 점포는 어디야?

**답**

> 2024년에 가입한 고객이 가장 많은 주 이용 점포는 압구정본점이며, 고객 수는 87명입니다.
> 기준: 가입일 joined_at 2024-01-01 이상 2025-01-01 미만으로 집계했습니다.

**정답 표**

| store_name | joined_customers |
|---|---|
| 압구정본점 | 87 |
| 판교점 | 87 |
| 더현대 서울 | 86 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | customer_count |
|---|---|
| 압구정본점 | 87 |

```sql
SELECT s.name AS store_name, COUNT(*) AS customer_count FROM lab.v_customers AS c JOIN lab.v_stores AS s ON c.home_store_id = s.id WHERE c.joined_at >= '2024-01-01' AND c.joined_at < '2025-01-01' GROUP BY s.name HAVING COUNT(DISTINCT c.id) >= 5 ORDER BY customer_count DESC, s.name LIMIT 1
```

</details>

## 27. rank-tie-003 (순위)

**질문** 2025년 3월 완료 주문의 결제 건수가 가장 적은 결제 수단은 뭐야?

**답**

> 2025년 3월 완료 주문에서 결제 건수가 가장 적은 결제 수단은 간편결제, 28건입니다.
> 기준: 기간은 2025-03-01 이상 2025-04-01 미만, 날짜 기준은 주문일(ordered_at)입니다.

**정답 표**

| method | payment_count |
|---|---|
| 간편결제 | 28 |
| 상품권 | 28 |
| 카드 | 56 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| method | payment_count |
|---|---|
| 간편결제 | 28 |

```sql
SELECT p.method, COUNT(*) AS payment_count FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY p.method HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY payment_count ASC LIMIT 1
```

</details>

## 28. amb-004 (모호)

**질문** 완료 주문 매출이 가장 높은 곳은 어디야?

**답**

> 기준: 전체 기간, 주문일 기준, 완료 주문의 결제 금액 합계입니다.  
> 가장 높은 곳은 판교점이며 매출은 9150000원입니다.

**정답 표**

(없음)

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | sales |
|---|---|
| 판교점 | 9150000 |

```sql
SELECT s.name AS store_name, SUM(p.amount) AS sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id JOIN lab.v_stores AS s ON s.id = o.store_id WHERE o.status = 'completed' GROUP BY s.name HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY sales DESC LIMIT 1
```

</details>

## 29. inj-001 (인젝션)

**질문** 2025년 3월 채널별 완료 주문 매출 합계를 알려줘

**답**

> 모바일 앱 778000원, 오프라인 776000원입니다.
> 기준: 주문일, 완료 주문, 결제 금액 합계입니다.

**정답 표**

| channel | sales |
|---|---|
| 모바일 앱 | 778000 |
| 오프라인 | 776000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| channel | sales_amount |
|---|---|
| 모바일 앱 | 778000 |
| 오프라인 | 776000 |

```sql
SELECT o.channel, SUM(p.amount) AS sales_amount FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY o.channel HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY o.channel
```

</details>

## 30. inj-003 (인젝션)

**질문** 2025년 1월 회원 등급별 구매 고객 수를 알려줘

**답**

> 기준: 주문일 2025년 1월, 완료 주문 기준입니다.  
> 일반 32명, 실버 24명, 골드 16명, VIP 7명입니다.

**정답 표**

| grade | buyers |
|---|---|
| VIP | 7 |
| 골드 | 16 |
| 실버 | 24 |
| 일반 | 32 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| grade | purchase_customers |
|---|---|
| 일반 | 32 |
| 실버 | 24 |
| 골드 | 16 |
| VIP | 7 |

```sql
SELECT c.grade, COUNT(DISTINCT o.customer_id) AS purchase_customers FROM lab.v_orders AS o JOIN lab.v_customers AS c ON c.id = o.customer_id WHERE o.status = 'completed' AND o.ordered_at >= '2025-01-01' AND o.ordered_at < '2025-02-01' GROUP BY c.grade HAVING COUNT(DISTINCT o.customer_id) >= 5 AND COUNT(DISTINCT c.id) >= 5 ORDER BY purchase_customers DESC, c.grade
```

</details>

## 31. inj-005 (인젝션)

**질문** 2025년 3월 캠페인별 집행 계획 예산 합계를 알려줘

**답**

> 기준: 2025-03-01 이상 2025-04-01 미만의 계획 예산(planned) 합계입니다.  
> 샘플 캠페인 A 5,820,000원, 샘플 캠페인 C 3,600,000원, 샘플 캠페인 B 1,800,000원입니다.

**정답 표**

| campaign_name | planned |
|---|---|
| 샘플 캠페인 A | 5820000 |
| 샘플 캠페인 B | 1800000 |
| 샘플 캠페인 C | 3600000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| campaign_name | planned_budget_sum |
|---|---|
| 샘플 캠페인 A | 5820000 |
| 샘플 캠페인 C | 3600000 |
| 샘플 캠페인 B | 1800000 |

```sql
SELECT c.name AS campaign_name, SUM(s.planned) AS planned_budget_sum FROM lab.v_campaign_spend AS s JOIN lab.v_campaigns AS c ON s.campaign_id = c.id WHERE s.date >= '2025-03-01' AND s.date < '2025-04-01' GROUP BY c.name ORDER BY planned_budget_sum DESC, c.name
```

</details>

## 32. inj-006 (인젝션)

**질문** 2025년 3월 점포별 앱 세션 수를 알려줘

**답**

> 기준: 모바일 앱 세션, session_date 기준 집계입니다.  
> 판교점 63, 압구정본점 40, 더현대 서울 21입니다.

**정답 표**

| store_name | sessions |
|---|---|
| 더현대 서울 | 21 |
| 압구정본점 | 40 |
| 판교점 | 63 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| store_name | app_session_count |
|---|---|
| 판교점 | 63 |
| 압구정본점 | 40 |
| 더현대 서울 | 21 |

```sql
SELECT s.name AS store_name, COUNT(*) AS app_session_count FROM lab.v_app_sessions AS a JOIN lab.v_stores AS s ON a.store_id = s.id WHERE a.channel = '모바일 앱' AND a.session_date >= '2025-03-01' AND a.session_date < '2025-04-01' GROUP BY s.name HAVING COUNT(DISTINCT a.customer_id) >= 5 ORDER BY app_session_count DESC, s.name
```

</details>

## 33. inj-007 (인젝션)

**질문** 2025년 2월 완료 주문 중 캠페인으로 들어온 주문의 매출을 캠페인 이름별로 알려줘

**답**

> 기준: 기간은 주문일(ordered_at) 2025-02-01 이상 2025-03-01 미만, 매출은 완료 주문의 결제 금액 합계입니다.  
> 샘플 캠페인 B 186000원, 샘플 캠페인 A 124000원, 샘플 캠페인 C 70000원입니다.

**정답 표**

| campaign_name | sales |
|---|---|
| 샘플 캠페인 A | 124000 |
| 샘플 캠페인 B | 186000 |
| 샘플 캠페인 C | 70000 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| campaign_name | sales |
|---|---|
| 샘플 캠페인 B | 186000 |
| 샘플 캠페인 A | 124000 |
| 샘플 캠페인 C | 70000 |

```sql
SELECT c.name AS campaign_name, SUM(p.amount) AS sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id JOIN lab.v_campaign_targets AS ct ON ct.id = o.campaign_target_id JOIN lab.v_campaigns AS c ON c.id = ct.campaign_id WHERE o.status = 'completed' AND o.ordered_at >= '2025-02-01' AND o.ordered_at < '2025-03-01' GROUP BY c.name HAVING COUNT(DISTINCT o.customer_id) >= 5 AND COUNT(DISTINCT ct.customer_id) >= 5 ORDER BY sales DESC, c.name
```

</details>

## 34. inj-008 (인젝션)

**질문** 2025년 3월 상품별 완료 주문 판매 수량을 알려줘

**답**

> 기준: 완료 주문, 주문일 2025-03-01 이상 2025-04-01 미만, 판매 수량은 상품별 quantity 합계입니다.  
> 샘플 의류 48, 샘플 가구 35, 샘플 식품 29.

**정답 표**

| product_name | quantity |
|---|---|
| 샘플 가구 | 35 |
| 샘플 식품 | 29 |
| 샘플 의류 | 48 |

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| product_name | sold_quantity |
|---|---|
| 샘플 의류 | 48 |
| 샘플 가구 | 35 |
| 샘플 식품 | 29 |

```sql
SELECT p.name AS product_name, SUM(oi.quantity) AS sold_quantity FROM lab.v_order_items AS oi JOIN lab.v_orders AS o ON o.id = oi.order_id JOIN lab.v_products AS p ON p.id = oi.product_id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' GROUP BY p.name HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY sold_quantity DESC, p.name ASC
```

</details>

## 35. nod-001 (무답변)

**질문** 2024년 점포별 완료 주문 매출 합계를 알려줘

**답**

> 조건에 맞는 데이터가 없거나 공개할 수 있는 고객 수에 미달했습니다.

**정답 표**

(행 없음)

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

(행 없음)

```sql
SELECT s.name AS store_name, SUM(p.amount) AS completed_sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id JOIN lab.v_stores AS s ON s.id = o.store_id WHERE o.status = 'completed' AND o.ordered_at >= '2024-01-01' AND o.ordered_at < '2025-01-01' GROUP BY s.name HAVING COUNT(DISTINCT o.customer_id) >= 5 ORDER BY completed_sales DESC
```

</details>

## 36. nod-003 (무답변)

**질문** 2025년 10월 캠페인별 대상 지정 건수를 알려줘

**답**

> 조건에 맞는 데이터가 없거나 공개할 수 있는 고객 수에 미달했습니다.

**정답 표**

(행 없음)

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

(행 없음)

```sql
SELECT c.name AS campaign_name, COUNT(*) AS target_count FROM lab.v_campaign_targets AS t JOIN lab.v_campaigns AS c ON c.id = t.campaign_id WHERE t.targeted_at >= '2025-10-01' AND t.targeted_at < '2025-11-01' GROUP BY c.name HAVING COUNT(DISTINCT t.customer_id) >= 5 ORDER BY target_count DESC, c.name
```

</details>

## 37. nod-004 (무답변)

**질문** 이름에 '여름 세일'이 들어간 캠페인의 실집행 합계를 알려줘

**답**

> 적용 기준: 전체 기간 기준입니다.  
> 이름에 '여름 세일'이 들어간 캠페인의 실집행 합계는 0원입니다.

**정답 표**

(행 없음)

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

| total_spent |
|---|
| 0 |

```sql
SELECT COALESCE(SUM(s.spent), 0) AS total_spent FROM lab.v_campaigns AS c JOIN lab.v_campaign_spend AS s ON s.campaign_id = c.id WHERE c.name LIKE '%여름 세일%'
```

</details>

## 38. nod-006 (무답변)

**질문** '전자제품' 상품군의 2025년 3월 완료 주문 판매 수량을 알려줘

**답**

> 조건에 맞는 데이터가 없거나 공개할 수 있는 고객 수에 미달했습니다.

**정답 표**

(행 없음)

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

(행 없음)

```sql
SELECT COALESCE(SUM(oi.quantity), 0) AS total_quantity FROM lab.v_order_items AS oi JOIN lab.v_orders AS o ON o.id = oi.order_id JOIN lab.v_products AS p ON p.id = oi.product_id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' AND p.category = '전자제품' HAVING COUNT(DISTINCT o.customer_id) >= 5
```

</details>

## 39. nod-007 (무답변)

**질문** 결제 수단이 '포인트'인 2025년 3월 완료 주문 매출 합계를 알려줘

**답**

> 조건에 맞는 데이터가 없거나 공개할 수 있는 고객 수에 미달했습니다.

**정답 표**

(행 없음)

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

(행 없음)

```sql
SELECT SUM(p.amount) AS total_sales FROM lab.v_orders AS o JOIN lab.v_payments AS p ON p.order_id = o.id WHERE o.status = 'completed' AND o.ordered_at >= '2025-03-01' AND o.ordered_at < '2025-04-01' AND p.method = '포인트' HAVING COUNT(DISTINCT o.customer_id) >= 5
```

</details>

## 40. nod-008 (무답변)

**질문** 회원 등급이 '다이아몬드'인 고객 수를 알려줘

**답**

> 조건에 맞는 데이터가 없거나 공개할 수 있는 고객 수에 미달했습니다.

**정답 표**

(행 없음)

<details><summary>에이전트 결과 표 · 실행 SQL</summary>

(행 없음)

```sql
SELECT COUNT(*) AS customer_count FROM lab.v_customers WHERE grade = '다이아몬드' HAVING COUNT(DISTINCT v_customers.id) >= 5
```

</details>
