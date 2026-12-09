import { useEffect, useState } from "react";
import { request, useApi } from "./api";
import type { Analytics } from "./api";
import { money, num, Trend } from "./components";
import "./sales-trend.css";

type Contribution = { label: string; amount: number };
type Evidence = {
  baseline: string;
  extreme: string | null;
  change: number | null;
  orders: number;
  orderChange: number | null;
  orderEffect: number | null;
  averageEffect: number | null;
  average: number | null;
  previousAverage: number | null;
  contribution: Contribution | null;
  category: Contribution | null;
  campaignChange: number | null;
  sessionChange: number | null;
};

const signed = (value: number, format: (value: number) => string) =>
  `${value > 0 ? "+" : value < 0 ? "−" : ""}${format(Math.abs(value))}`;

type Summary = { status: "ready"; text: string } | { status: "unavailable" | "error" };

function HoverAnalysis({ url, day }: { url: string; day?: Evidence }) {
  const [result, setResult] = useState<Summary | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      request<Summary>(url, { method: "POST", signal: controller.signal })
        .then(result => {
          if (!controller.signal.aborted) setResult(result);
        })
        .catch(() => {
          if (!controller.signal.aborted) setResult({ status: "error" });
        });
    }, 450);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [url]);

  const contributor = day?.contribution;
  const fallback = contributor
    ? `${contributor.label} 매출이 전주 같은 요일보다 ${money(Math.abs(contributor.amount))} ${contributor.amount > 0 ? "늘었어요" : "줄었어요"}.`
    : day?.change != null
      ? `전주 같은 요일 대비 전체 매출 변화는 ${signed(day.change, money)}예요.`
      : null;
  return (
    <p className="sales-insight-summary" role="status">
      {!result && <><span className="sales-insight-spinner" aria-hidden="true" /> 매출 변화 근거를 분석하는 중이에요.</>}
      {result?.status === "ready" && <><span className="sales-insight-ai">AI 분석</span> {result.text}</>}
      {result && result.status !== "ready" && (
        fallback
          ? <><span className="sales-insight-ai">DB 집계 요약</span> {fallback}</>
          : "AI 설명을 가져오지 못했어요."
      )}
    </p>
  );
}

function EvidenceTable({ date, sales, day }: { date: string; sales: number; day: Evidence }) {
  const rows = [
    { label: "매출", current: sales, previous: day.change == null ? null : sales - day.change, format: money },
    { label: "완료 주문", current: day.orders, previous: day.orderChange == null ? null : day.orders - day.orderChange, format: (value: number) => `${num(value)}건` },
    { label: "객단가", current: day.average, previous: day.previousAverage, format: money },
  ];
  return (
    <table className="sales-insight-evidence">
      <caption>분석 근거</caption>
      <thead>
        <tr>
          <th scope="col">지표</th>
          <th scope="col">전주 {day.baseline.slice(5)}</th>
          <th scope="col">당일 {date.slice(5)}</th>
          <th scope="col">변화</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(({ label, current, previous, format }) => (
          <tr key={label}>
            <th scope="row">{label}</th>
            <td>{previous == null ? "—" : format(previous)}</td>
            <td>{current == null ? "—" : format(current)}</td>
            <td>{current == null || previous == null ? "—" : signed(current - previous, format)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function SalesTrend({ data, query }: { data: Analytics; query: string }) {
  const path = `/api/sales-insights?${query}`;
  const evidence = useApi<Record<string, Evidence>>(path);
  const trend = new Map(data.sales.trend.map(point => [point.date, point]));
  return <Trend data={data} salesTooltip={date => {
    const point = trend.get(date);
    if (!point) return null;
    const day = evidence.data?.[date];
    const analysisUrl = `${path}&date=${encodeURIComponent(date)}`;
    return (
      <div className="sales-insight-tooltip">
        <div className="sales-insight-heading">
          <time dateTime={date}>{date}</time>
          {day?.extreme && <span>선택 기간 {day.extreme}</span>}
        </div>
        <strong>{money(point.sales)}</strong>
        {day?.change != null && (
          <div className="sales-insight-change">
            전주 같은 요일 ({day.baseline.slice(5)}) 대비 {signed(day.change, money)}
          </div>
        )}
        <HoverAnalysis key={analysisUrl} url={analysisUrl} day={day} />
        {day && <EvidenceTable date={date} sales={point.sales} day={day} />}
        {day && (
          <dl>
            {day.contribution && <><dt>점포·채널</dt><dd>{day.contribution.label} {signed(day.contribution.amount, money)}</dd></>}
            {day.category && <><dt>상품군</dt><dd>{day.category.label} {signed(day.category.amount, money)}</dd></>}
            {!!day.campaignChange && <><dt>캠페인 연결 주문</dt><dd>{signed(day.campaignChange, num)}건</dd></>}
            {!!day.sessionChange && <><dt>앱 세션</dt><dd>{signed(day.sessionChange, num)}회</dd></>}
          </dl>
        )}
        {day?.orderEffect != null && day.averageEffect != null && (
          <p>매출 변화 분해 · 주문 수 {signed(day.orderEffect, money)} / 객단가 {signed(day.averageEffect, money)}</p>
        )}
        {day && day.change == null && <p>전주 같은 요일의 비교 자료가 없어요.</p>}
        {!day && <p>{evidence.error ? "상세 근거를 불러오지 못했어요." : "상세 근거를 불러오는 중이에요."}</p>}
      </div>
    );
  }} />;
}
