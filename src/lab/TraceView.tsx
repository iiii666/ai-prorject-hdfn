// 하네스 Trace를 그대로 시각화한다: 턴별 도구, 토큰, 비용, 시간, 게이트 이벤트, 정지 사유.
// SQL 에이전트 탭과 에이전트 평가 탭이 함께 쓴다.
import { stopTone, usd, type LabEvent, type TraceTurn } from "./lab-api";

function eventText(e: LabEvent) {
  const who = e.by === "user" ? "사용자" : e.tool === "sqlguard" ? "sqlguard" : "게이트";
  const verdict =
    e.approved === null ? "승인 대기" : e.approved ? "승인" : "차단·거절";
  return `${who} ${verdict}${e.reason ? ` · ${e.reason}` : ""}`;
}

export default function TraceView({
  trace,
  stopReason,
  events = [],
  compact = false,
}: {
  trace: TraceTurn[];
  stopReason: string | null;
  events?: LabEvent[];
  compact?: boolean;
}) {
  const tokens = trace.reduce((a, t) => a + t.input_tokens + t.output_tokens, 0);
  const cost = trace.reduce((a, t) => a + t.cost_usd, 0);
  const ms = trace.reduce((a, t) => a + t.ms + (t.tool_ms || 0), 0);
  const outside = events.filter((e) => !e.turn);
  return (
    <div className={`lab-trace ${compact ? "compact" : ""}`}>
      <div className="lab-trace-summary">
        <span className={`lab-stop ${stopTone(stopReason)}`}>
          {stopReason || "실행 중"}
        </span>
        <span>턴 {trace.length}</span>
        <span>토큰 {tokens.toLocaleString("ko-KR")}</span>
        <span>비용 {usd(cost)}</span>
        <span>시간 {(ms / 1000).toFixed(1)}초</span>
      </div>
      {outside.map((e, i) => (
        <div className="lab-trace-event bad" key={`o${i}`}>
          {e.tool === "input_gate" ? "입력 게이트" : e.tool} · {eventText(e)}
        </div>
      ))}
      <ol aria-label="턴별 트레이스">
        {trace.map((t) => (
          <li key={t.turn}>
            <div className="lab-trace-row">
              <b>턴 {t.turn}</b>
              <span className="lab-trace-tools">
                {t.tools.length ? (
                  t.tools.map((n, i) => <code key={i}>{n}</code>)
                ) : (
                  <em>최종 답변</em>
                )}
              </span>
              <span>
                {t.input_tokens.toLocaleString("ko-KR")}→
                {t.output_tokens.toLocaleString("ko-KR")} 토큰
              </span>
              <span>{usd(t.cost_usd)}</span>
              <span>
                {t.ms}
                {t.tool_ms ? `+${t.tool_ms}` : ""}ms
              </span>
            </div>
            {t.events.map((e, i) => (
              <div
                className={`lab-trace-event ${e.approved === false ? "bad" : e.approved ? "ok" : "wait"}`}
                key={i}
              >
                {e.tool} ({e.grade || "-"}) · {eventText(e)}
              </div>
            ))}
          </li>
        ))}
      </ol>
    </div>
  );
}
