import { all, dateAdd } from "./db.mjs";
import { openAI } from "./custom.mjs";

const schema = {
  type: "object",
  additionalProperties: false,
  required: ["days"],
  properties: {
    days: {
      type: "array",
      items: {
        type: "object",
        additionalProperties: false,
        required: ["date", "text"],
        properties: { date: { type: "string" }, text: { type: "string" } },
      },
    },
  },
};

const delta = (now, before) => now - before;
const average = (sales, orders) => orders ? Math.round(sales / orders) : null;

export async function salesInsights(f, dateToSummarize = null) {
  if (dateToSummarize !== null) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(dateToSummarize) ||
        dateToSummarize < f.start || dateToSummarize > f.end ||
        !Number.isFinite(Date.parse(dateToSummarize)) ||
        new Date(dateToSummarize).toISOString().slice(0, 10) !== dateToSummarize)
      throw new Error("400:조회 범위 안의 날짜를 선택하세요.");
    if (!process.env.OPENAI_API_KEY) return { status: "unavailable" };
  }
  const start = dateAdd(f.start, -7);
  const where = (date) =>
    `${date} ${dateToSummarize ? "IN (?, ?)" : "BETWEEN ? AND ?"}${f.store ? " AND o.store_id=?" : ""}${f.channel ? " AND o.channel=?" : ""}`;
  const args = [dateToSummarize ? dateAdd(dateToSummarize, -7) : start, dateToSummarize || f.end, ...(f.store ? [Number(f.store)] : []), ...(f.channel ? [f.channel] : [])];
  const [orders, categories, sessions] = await Promise.all([
    all(`SELECT o.ordered_at date, s.name, o.channel, SUM(o.amount) sales, COUNT(*) orders,
      SUM(CASE WHEN o.campaign_target_id IS NOT NULL THEN 1 ELSE 0 END) campaign
      FROM dw_fact_orders o JOIN stores s ON s.id=o.store_id
      WHERE ${where("o.ordered_at")} GROUP BY o.ordered_at,s.name,o.channel`, args),
    all(`SELECT o.ordered_at date, p.category name, SUM(i.quantity*i.unit_price) sales
      FROM dw_fact_orders o JOIN order_items i ON i.order_id=o.id JOIN products p ON p.id=i.product_id
      WHERE ${where("o.ordered_at")} GROUP BY o.ordered_at,p.category`, args),
    all(`SELECT o.session_date date, COUNT(*) sessions FROM app_sessions o
      WHERE ${where("o.session_date")} GROUP BY o.session_date`, args),
  ]);
  const totals = new Map();
  const app = new Map(sessions.map(row => [row.date, row.sessions]));
  const orderDays = Map.groupBy(orders, row => row.date);
  const categoryDays = Map.groupBy(categories, row => row.date);
  for (const [date, rows] of orderDays) {
    totals.set(date, rows.reduce((t, r) => ({
      sales: t.sales + r.sales, orders: t.orders + r.orders, campaign: t.campaign + r.campaign,
    }), { sales: 0, orders: 0, campaign: 0 }));
  }
  const empty = { sales: 0, orders: 0, campaign: 0 };
  function biggestChange(rows, date, baseline, name, direction) {
    const differences = new Map();
    for (const row of rows.get(date) || []) differences.set(name(row), row.sales);
    for (const row of rows.get(baseline) || []) {
      differences.set(name(row), delta(differences.get(name(row)) || 0, row.sales));
    }
    const [label, amount] = [...differences].sort((a, b) => direction * (b[1] - a[1]))[0] || [];
    return direction * amount > 0 ? { label, amount } : null;
  }

  const days = Array.from({ length: dateToSummarize ? 1 : f.days }, (_, index) => {
    const date = dateToSummarize || dateAdd(f.start, index);
    const baseline = dateAdd(date, -7);
    const now = totals.get(date) || empty;
    const before = totals.get(baseline) || empty;
    return { date, baseline, now, before };
  });
  const highest = Math.max(...days.map(d => d.now.sales));
  const lowest = Math.min(...days.map(d => d.now.sales));
  const evidence = days.map(({ date, baseline, now, before }) => {
    const change = delta(now.sales, before.sales);
    const direction = Math.sign(change);
    const comparable = totals.has(baseline);
    const orderEffect = comparable && now.orders && before.orders
      ? Math.round((now.orders - before.orders) *
          (now.sales / now.orders + before.sales / before.orders) / 2)
      : null;
    return {
      date, baseline, sales: now.sales,
      extreme: highest === lowest ? null : now.sales === highest ? "최고점" : now.sales === lowest ? "최저점" : null,
      change: comparable ? change : null,
      orders: now.orders,
      orderEffect,
      averageEffect: orderEffect === null ? null : change - orderEffect,
      orderChange: comparable ? delta(now.orders, before.orders) : null,
      average: average(now.sales, now.orders),
      previousAverage: average(before.sales, before.orders),
      contribution: comparable ? biggestChange(orderDays, date, baseline, r => `${r.name} · ${r.channel}`, direction) : null,
      category: comparable ? biggestChange(categoryDays, date, baseline, r => r.name, direction) : null,
      campaignChange: comparable ? delta(now.campaign, before.campaign) : null,
      sessionChange: comparable && (app.has(date) || app.has(baseline)) ? delta(app.get(date) || 0, app.get(baseline) || 0) : null,
    };
  });
  if (dateToSummarize === null)
    return Object.fromEntries(evidence.map(day => [day.date, day]));

  try {
    const result = await openAI(
      "매출 차트 툴팁을 작성한다. 제공된 자료만 바탕으로 90자 이내 한국어 한 문장을 쓴다. 전주 같은 요일과 비교해 가장 큰 점포·채널 또는 상품군 기여를 짚는다. 비교 자료가 없으면 당일 관측값만 설명한다. 캠페인과 앱 세션 변화를 인과관계로 단정하지 않는다. 수치와 날짜를 지어내지 않는다.",
      evidence,
      schema,
    );
    const text = result.days?.find(day => day.date === dateToSummarize)?.text?.trim();
    return text ? { status: "ready", text: text.slice(0, 160) } : { status: "error" };
  } catch {
    return { status: "error" };
  }
}
