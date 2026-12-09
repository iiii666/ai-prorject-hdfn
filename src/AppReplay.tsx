import { useEffect, useState } from "react";
import { Pause, Play, Search } from "lucide-react";
import { request, useApi } from "./api";
import { num, Panel, pct } from "./components";
import ReplayPhone, { type ReplayScreen } from "./ReplayPhone";
import "./app-replay.css";

type Session = {
  id: number;
  customer_id: number;
  customer: string;
  date: string;
  store: string;
  duration_seconds: number;
  viewed_product: number;
  added_cart: number;
  order_id: number | null;
};
type Replay = {
  session: Session;
  events: { screen: ReplayScreen; action: string; at: number; duration: number; target?: string }[];
  lastStage: ReplayScreen;
  demo: boolean;
  focusTarget?: string;
  duration: number;
};
type Analysis = { status: "purchased" } | {
  status: "ready";
  mode: "rules" | "ai";
  observation: string;
  hypothesis: string;
  experiment: string;
  cohortLabel: string;
  comparisonStart: string;
  cohort: { sessions: number; purchased: number };
};

function clock(seconds: number) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function ReplayPlayer({ replay, path }: { replay: Replay; path: string }) {
  const { session, events, lastStage, demo, duration, focusTarget } = replay;
  const speed = demo ? 2 : 10;
  const [position, setPosition] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [error, setError] = useState("");
  const activeIndex = events.reduce((active, event, index) => event.at <= position ? index : active, 0);
  const activeEvent = events[activeIndex];

  useEffect(() => {
    if (!playing || position >= duration) return;
    const timer = window.setTimeout(() => setPosition(Math.min(position + 1, duration)), 1000 / speed);
    return () => window.clearTimeout(timer);
  }, [playing, position, duration, speed]);

  useEffect(() => {
    if (!attempt) return;
    const controller = new AbortController();
    request<Analysis>(path, { method: "POST", signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setAnalysis(value); })
      .catch(cause => {
        if (!controller.signal.aborted)
          setError(cause instanceof Error ? cause.message : "분석을 완료하지 못했어요.");
      });
    return () => controller.abort();
  }, [attempt, path]);

  function analyze() {
    setPlaying(false);
    setPosition((events.find(event => focusTarget && event.target === focusTarget) ?? events.at(-1)!).at);
    setAnalysis(null);
    setError("");
    setAttempt(value => value + 1);
  }

  return (
    <div className="app-replay-body">
      <section className="app-replay-facts">
        <h3>{session.customer} · {session.date}</h3>
        <p>{session.store} · {demo ? "시연 길이" : "체류"} {clock(duration)} · {session.order_id == null ? "연결 주문 없음" : "주문 연결됨"}</p>
        <p className="muted">{demo ? "시연 기록" : "DB 기록"} · 상품 조회 {session.viewed_product ? "있음" : "없음"} · 장바구니 {session.added_cart ? "있음" : "없음"}</p>
      </section>
      <p className="app-replay-note">{demo ? "시연 경로 · 화면과 행동은 1분 발표용 시나리오입니다. 비교 집계는 같은 점포에서 해당 단계에 도달한 DB 세션을 사용합니다." : "시연 경로 · 화면 순서와 구간별 체류 시간은 세션 요약으로 재구성한 예시입니다."}</p>
      <div className="app-replay-grid">
        <section aria-label="시연 타임라인">
          <div className="app-replay-player">
            <button type="button" onClick={() => {
              if (position >= duration) { setPosition(0); setPlaying(true); }
              else setPlaying(!playing);
            }} disabled={!duration}>
              {playing && position < duration ? <Pause size={16} /> : <Play size={16} />}
              {playing && position < duration ? "일시정지" : "재생"}
            </button>
            <span>{clock(position)} / {clock(duration)} · {speed}배속</span>
          </div>
          <input aria-label="재생 위치" type="range" min={0} max={duration} value={position}
            disabled={!duration} onChange={event => { setPlaying(false); setPosition(Number(event.target.value)); }} />
          <ol className="app-replay-timeline">
            {events.map((event, index) => (
              <li key={`${event.at}:${event.screen}`}>
                <button type="button" aria-current={index === activeIndex ? "step" : undefined}
                  onClick={() => { setPlaying(false); setPosition(event.at); }}>
                  <time>{clock(event.at)}</time><span>{event.action}</span><span>{event.duration ? `${event.duration}초` : "종료"}</span>
                </button>
              </li>
            ))}
          </ol>
          {lastStage !== "purchase" && (
            <button className="app-replay-analysis-button" type="button"
              disabled={attempt > 0 && !analysis && !error} onClick={analyze}>
              연결 주문 없는 세션 분석
            </button>
          )}
        </section>
        <ReplayPhone screen={activeEvent.screen} target={activeEvent.target} />
      </div>
      {attempt > 0 && !analysis && !error && <p role="status">비교 세션을 집계하고 개선 실험을 정리하고 있어요.</p>}
      {error && <p role="alert">{error}</p>}
      {analysis?.status === "ready" && (
        <section className="app-replay-findings" aria-label="세션 분석 결과">
          <h3>{analysis.mode === "ai" ? "AI 이탈 분석" : "세션 점검 결과"}</h3>
          <dl>
            <dt>관찰된 행동</dt><dd>{analysis.observation}</dd>
            <dt>비교 집계</dt><dd>{session.store} · {analysis.comparisonStart} ~ {session.date} · {analysis.cohortLabel}
              <br />{analysis.cohort.sessions > 0
                ? `${num(analysis.cohort.sessions)}건 중 ${num(analysis.cohort.purchased)}건 주문 연결 (${pct(100 * analysis.cohort.purchased / analysis.cohort.sessions)})`
                : "이 점포와 비교 기간에 해당하는 DB 세션이 없어요."}
            </dd>
            <dt>이탈 가설</dt><dd>{analysis.hypothesis}</dd>
            <dt>개선 실험</dt><dd>{analysis.experiment}</dd>
          </dl>
        </section>
      )}
    </div>
  );
}

export default function AppReplay({ query }: { query: string }) {
  const base = `/api/app-replay?${query}`;
  const [search, setSearch] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [id, setId] = useState<number | null>(null);
  const list = useApi<Session[]>(submitted ? `${base}&${submitted}` : null);
  const demoMode = /^q=123(?:45[6-9]|460)$/.test(submitted);
  const selected = list.data?.find(session => session.id === id) ?? (demoMode ? list.data?.[0] : undefined);
  const path = selected ? `${base}&session=${selected.id}&${submitted}` : null;
  const replay = useApi<Replay>(path);
  const playerReady = path && replay.data && replay.data.session.id === selected?.id;
  return (
    <Panel title="고객 세션 리플레이" className="app-replay">
      <form className="app-replay-controls" onSubmit={event => {
        event.preventDefault();
        if (!search.trim()) return;
        setId(null);
        setSubmitted(`q=${encodeURIComponent(search.trim())}`);
      }}>
        <label className="search"><Search size={16} />
          <input aria-label="고객 이름 또는 번호" placeholder="고객 이름 또는 번호" value={search}
            onChange={event => setSearch(event.target.value)} />
        </label>
        <button type="submit" disabled={!search.trim()}>세션 검색</button>
      </form>
      {submitted && list.loading && <p role="status">세션을 찾는 중이에요.</p>}
      {submitted && list.error && <p role="alert">{list.error}</p>}
      {submitted && list.data?.length === 0 && <p>선택한 기간과 점포에 일치하는 앱 세션이 없어요.</p>}
      {!demoMode && !!list.data?.length && (
        <label className="app-replay-picker">방문 세션
          <select value={id ?? ""} onChange={event => setId(event.target.value ? Number(event.target.value) : null)}>
            <option value="">세션을 선택하세요</option>
            {list.data.map(item => <option key={item.id} value={item.id}>
              {item.customer} (고객 {item.customer_id}) · {item.date} · {item.store} · 세션 {item.id}
            </option>)}
          </select>
        </label>
      )}
      {path && !playerReady && !replay.error && <p role="status">세션 기록을 불러오는 중이에요.</p>}
      {path && replay.error && <p role="alert">{replay.error}</p>}
      {playerReady && <ReplayPlayer key={path} replay={replay.data!} path={path} />}
    </Panel>
  );
}
