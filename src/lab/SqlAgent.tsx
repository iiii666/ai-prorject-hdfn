// SQL 에이전트 탭: 질문 → 스키마 탐색 → SQL 작성·검증 → 사용자 승인 후 실행 (PLAN §4.7).
import { useCallback, useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Bot,
  Check,
  Pencil,
  Play,
  RotateCw,
  Save,
  ShieldCheck,
  Timer,
  Trash2,
  X,
} from "lucide-react";
import {
  lab,
  stopTone,
  type Cell,
  type LabResult,
  type Pending,
  type SavedQuery,
  type SessionSummary,
  type SqlSession,
  type TimelineItem,
} from "./lab-api";
import TraceView from "./TraceView";
import ServiceDown from "./ServiceDown";
import { useLabHealth } from "./lab-health";
import "./lab.css";

const EXAMPLES = [
  "점포별 매출 합계를 알려줘",
  "고객 등급별 고객 수를 알려줘",
  "채널별 주문 수를 알려줘",
  "매출 알려줘",
];
const STATUS_TEXT: Record<SqlSession["status"], string> = {
  running: "진행 중",
  done: "완료",
  needs_approval: "승인 대기",
  needs_input: "입력 대기",
  stopped: "정지",
};

const isNum = (v: Cell) => typeof v === "number";
const seconds = (ms: number) => `${(ms / 1000).toFixed(1)}초`;

// 답변을 만드는 동안 사용자가 기다린 시간을 0.1초 단위로 보여 준다.
function Elapsed({ since, label }: { since: number; label: string }) {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(performance.now()), 100);
    return () => window.clearInterval(id);
  }, []);
  return (
    <span className="lab-elapsed" role="timer" aria-label={label}>
      {seconds(Math.max(0, now - since))}
    </span>
  );
}

function ResultView({ result }: { result: LabResult }) {
  const label = result.columns.findIndex((_, i) =>
    result.rows.some((r) => typeof r[i] === "string"),
  );
  const value = result.columns.findIndex(
    (_, i) => i !== label && result.rows.every((r) => isNum(r[i]) || r[i] === null),
  );
  // Numeric strings preserve precision that JavaScript charts cannot represent safely.
  const hasPreciseNumeric = result.rows.some((r) =>
    r.some((v) => typeof v === "string" && /^-?\d+(?:\.\d+)?$/.test(v)),
  );
  const chartable =
    !hasPreciseNumeric && label >= 0 && value >= 0 && result.rows.length > 1 && result.rows.length <= 40;
  const data = chartable
    ? [...result.rows]
        .map((r) => ({ name: String(r[label]), value: Number(r[value]) }))
        .sort((a, b) =>
          /^\d{4}-\d{2}/.test(a.name) ? a.name.localeCompare(b.name) : 0,
        )
    : [];
  return (
    <div className="lab-result">
      {result.intent_check?.status === "review" && (
        <p className="lab-held-note" role="status">
          질문 조건 확인 필요: {result.intent_check.checks.filter((c) => c.status === "review").map((c) => c.reason).join(" ")}
        </p>
      )}
      {result.privacy_cached && (
        <p className="lab-note" role="status">
          반복 조회 보호를 위해 이전 결과를 표시합니다. 조회 시각: {result.privacy_cached_at ? new Date(result.privacy_cached_at).toLocaleString("ko-KR") : "알 수 없음"}
        </p>
      )}
      {chartable && (
        <div className="lab-chart" aria-label="결과 차트">
          <ResponsiveContainer width="100%" height={190}>
            <BarChart data={data} margin={{ left: 8, right: 8, top: 8 }}>
              <CartesianGrid stroke="#eef2f8" vertical={false} />
              <XAxis dataKey="name" tick={{ fontSize: 10 }} interval={0} />
              <YAxis
                tick={{ fontSize: 10 }}
                width={70}
                tickFormatter={(v: number) =>
                  v >= 1e8 ? `${(v / 1e8).toFixed(1)}억` : v.toLocaleString("ko-KR")
                }
              />
              <Tooltip
                formatter={(v) => Number(v).toLocaleString("ko-KR")}
                labelStyle={{ fontSize: 11 }}
              />
              <Bar dataKey="value" name={result.columns[value]} fill="#2e65dd" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
      <div className="lab-table-wrap">
        <table aria-label="실행 결과">
          <thead>
            <tr>
              {result.columns.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.rows.slice(0, 100).map((r, i) => (
              <tr key={i}>
                {r.map((v, j) => (
                  <td key={j} className={isNum(v) ? "num" : ""}>
                    {isNum(v) ? (v as number).toLocaleString("ko-KR") : String(v ?? "")}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="lab-note">
        {result.rows.length}행
        {result.rows.length > 100 ? " 중 앞 100행 표시" : ""}
        {result.truncated ? " · 500행 상한으로 잘림" : ""}
        {result.privacy_filtered ? " · 고객 5명 미만인 그룹 제외" : ""}
      </p>
    </div>
  );
}

function Answer({ text, held }: { text: string; held: string[] }) {
  const parts = text.split(/(\d[\d,]*(?:\.\d+)?)/g);
  return (
    <p className="lab-answer-text">
      {parts.map((p, i) =>
        /^\d/.test(p) && held.includes(p.replace(/,/g, "")) ? (
          <mark key={i} className="lab-held" title="근거(실행 결과)에 없는 숫자">
            {p}
          </mark>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </p>
  );
}

function SqlCard({
  pending,
  busy,
  onDecide,
}: {
  pending: Pending;
  busy: boolean;
  onDecide: (approved: boolean, sql?: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [sql, setSql] = useState(pending.args.sql || "");
  const c = pending.check;
  return (
    <section className="lab-card lab-sql-card" aria-label="SQL 승인">
      <div className="lab-card-head">
        <h3>
          <ShieldCheck size={16} /> 실행 승인이 필요합니다
        </h3>
        <button
          className="outline"
          aria-pressed={editing}
          onClick={() => setEditing((v) => !v)}
        >
          <Pencil size={13} /> {editing ? "수정 중" : "수정"}
        </button>
      </div>
      <p className="lab-purpose">{pending.args.purpose}</p>
      {editing ? (
        <textarea
          aria-label="실행할 SQL"
          value={sql}
          onChange={(e) => setSql(e.target.value)}
          rows={7}
          spellCheck={false}
        />
      ) : (
        <pre className="lab-sql">{c?.sql || pending.args.sql}</pre>
      )}
      <p className={`lab-check ${c?.ok ? "ok" : "bad"}`}>
        {c
          ? c.ok
            ? `정적 검사 통과 · EXPLAIN 예상 비용 ${c.estimated_cost?.toLocaleString("ko-KR")} · 예상 ${c.estimated_rows?.toLocaleString("ko-KR")}행`
            : `검사 실패: ${c.reason}`
          : "검사 정보 없음"}
      </p>
      {c?.intent_check?.status === "review" && (
        <p className="lab-held-note" role="status">
          원본 SQL의 질문 조건 확인 필요: {c.intent_check.checks.filter((item) => item.status === "review").map((item) => item.reason).join(" ")}
        </p>
      )}
      {editing && <p className="lab-note">수정한 SQL의 질문 조건은 실행 후 다시 확인합니다.</p>}
      <p className="lab-note">
        lab_reader 역할 · 읽기 전용 트랜잭션 · 5초 제한 · 최대 500행으로
        실행합니다.
        {c?.privacy_applied && " 고객 5명 미만인 그룹은 제외합니다."}
        {" 질문 조건은 일부 표현만 자동 확인하므로 SQL을 함께 검토해 주세요."}
      </p>
      <div className="lab-actions">
        <button
          className="primary"
          disabled={busy}
          onClick={() => onDecide(true, editing ? sql : undefined)}
        >
          <Check size={14} /> 실행 승인
        </button>
        <button className="outline" disabled={busy} onClick={() => onDecide(false)}>
          <X size={14} /> 거절
        </button>
      </div>
    </section>
  );
}

function AskCard({
  pending,
  busy,
  onAnswer,
}: {
  pending: Pending;
  busy: boolean;
  onAnswer: (option: string) => void;
}) {
  return (
    <section className="lab-card lab-ask" aria-label="되묻기">
      <h3>{pending.args.question}</h3>
      <div className="lab-options">
        {(pending.args.options || []).map((o) => (
          <button key={o} className="outline" disabled={busy} onClick={() => onAnswer(o)}>
            {o}
          </button>
        ))}
      </div>
    </section>
  );
}

function Step({ item }: { item: Extract<TimelineItem, { kind: "tool" }> }) {
  const [open, setOpen] = useState(false);
  // 사용자가 고쳐 승인했다면 실제로 실행한 SQL을 보여 준다.
  const arg = item.edited_sql
    ? item.edited_sql
    : typeof item.args.sql === "string"
      ? item.args.sql
      : Object.values(item.args).map(String).join(", ");
  return (
    <li className={`lab-step ${item.error ? "error" : ""} ${item.pending ? "pending" : ""}`}>
      <button className="lab-step-head" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <span className="lab-step-turn">{item.turn ?? "·"}</span>
        <code>{item.name}</code>
        <span className="lab-grade">
          {item.grade}
          {item.edited_sql ? " · 수정 승인" : ""}
        </span>
        <span className="lab-step-arg">{arg}</span>
        <span className="lab-step-state">
          {item.pending ? "대기" : item.error ? "오류" : "완료"}
        </span>
      </button>
      {open && item.output && <pre className="lab-step-out">{item.output}</pre>}
    </li>
  );
}

export default function SqlAgent() {
  const { health, error: down, retry } = useLabHealth();
  const [session, setSession] = useState<SqlSession | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [saved, setSaved] = useState<SavedQuery[]>([]);
  const [question, setQuestion] = useState("");
  // 기본은 실제 AI. 서비스에 키가 없어 live를 못 쓰면 샘플 시연으로 바꾼다.
  const [mode, setMode] = useState("live");
  const [busy, setBusy] = useState(false);
  // 이번 요청(질문·승인·답변 한 번)이 시작된 시각과, 끝난 요청이 걸린 시간
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [lastMs, setLastMs] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // 고객 집계 보호 기간: 서버가 알려 준 남은 시간을 종료 시각으로 바꿔 두고 화면에서 1초마다 줄인다.
  const [guardEnds, setGuardEnds] = useState<number | null>(null);
  const [guardLeft, setGuardLeft] = useState(0);
  const refreshGuard = useCallback(() => {
    lab
      .privacy()
      .then((r) => setGuardEnds(r.remaining_seconds > 0 ? Date.now() + r.remaining_seconds * 1000 : null))
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (health?.database === "ok") refreshGuard();
  }, [health, refreshGuard]);
  // 질문·승인이 끝날 때마다 다시 읽는다(새 보호 기간이 시작됐을 수 있다).
  useEffect(() => {
    if (!busy && health?.database === "ok") refreshGuard();
  }, [busy, session?.id, health, refreshGuard]);
  useEffect(() => {
    if (guardEnds === null) {
      setGuardLeft(0);
      return;
    }
    const tick = () => {
      const left = Math.max(0, Math.ceil((guardEnds - Date.now()) / 1000));
      setGuardLeft(left);
      if (left === 0) {
        setGuardEnds(null);
        refreshGuard();
      }
    };
    tick();
    const t = setInterval(tick, 1000);
    return () => clearInterval(t);
  }, [guardEnds, refreshGuard]);

  useEffect(() => {
    if (health && !health.modes.includes("live")) setMode("demo");
  }, [health]);

  const refreshLists = useCallback(() => {
    lab.sessions().then((r) => setSessions(r.sessions)).catch(() => {});
    lab.saved().then((r) => setSaved(r.saved)).catch(() => {});
  }, []);
  useEffect(() => {
    if (health?.database === "ok") refreshLists();
  }, [health, refreshLists]);

  function removeSession(s: SessionSummary) {
    if (!window.confirm(`이 세션을 삭제할까요?\n\n"${s.question}"\n\n삭제하면 되돌릴 수 없습니다.`)) return;
    lab
      .remove(s.id)
      .then(() => {
        setSessions((list) => list.filter((x) => x.id !== s.id));
        if (session?.id === s.id) {
          setSession(null);
          setLastMs(null);
        }
      })
      .catch((e) => setError(e.message));
  }

  async function drive(start: Promise<SqlSession>) {
    const t0 = performance.now();
    setBusy(true);
    setStartedAt(t0);
    setLastMs(null);
    setError("");
    setNotice("");
    try {
      let s = await start;
      setSession(s);
      // 정지 사유(승인·입력 대기, 완료, 예산)가 나올 때까지 step을 이어 부른다.
      for (let i = 0; i < 6 && s.status === "running"; i++) {
        s = await lab.step(s);
        setSession(s);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      setStartedAt(null);
      setLastMs(performance.now() - t0);
      refreshLists();
    }
  }

  if (down && !health)
    return <ServiceDown error={down} onRetry={retry} />;
  if (!health)
    return (
      <div className="loading-panel" role="status">
        에이전트 서비스 상태를 확인하고 있습니다…
      </div>
    );
  if (down) return <ServiceDown error={down} onRetry={retry} />;

  const pending = session?.pending[0];
  const live = mode === "live";
  return (
    <div className="lab">
      <div className="lab-bar">
        <span className={`lab-badge ${live ? "live" : "demo"}`}>
          {live ? `실제 AI · ${health.model}` : "샘플 시연 · 규칙 기반"}
        </span>
        <label>
          실행 모드
          <select aria-label="실행 모드" value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="demo">샘플 시연 (규칙 기반, 비용 없음)</option>
            <option value="live" disabled={!health.modes.includes("live")}>
              실제 AI ({health.model}){health.modes.includes("live") ? "" : " · 키 없음"}
            </option>
          </select>
        </label>
        <span
          className={`lab-time ${guardLeft > 0 ? "bad" : ""}`}
          aria-label="고객 집계 보호 기간"
          title="비슷한 고객 집계는 보호 기간에 한 번만 조회할 수 있습니다."
        >
          {guardLeft > 0
            ? `고객 집계 보호 중 · 남은 시간 ${Math.floor(guardLeft / 60)}분 ${String(guardLeft % 60).padStart(2, "0")}초`
            : "고객 집계 조회 가능"}
        </span>
      </div>
      <div className="lab-layout">
        <aside className="lab-side">
          <h3>이전 세션</h3>
          <ul className="lab-list lab-list-scroll">
            {sessions.length === 0 && <li className="lab-empty">아직 없습니다.</li>}
            {sessions
              .map((s) =>
                s.id === session?.id
                  ? { ...s, status: session.status, stop_reason: session.stop_reason }
                  : s,
              )
              .map((s) => (
              <li key={s.id} className="lab-session-item">
                <button
                  className={session?.id === s.id ? "active" : ""}
                  onClick={() => {
                    setLastMs(null);
                    setQuestion("");
                    lab.session(s.id).then(setSession).catch((e) => setError(e.message));
                  }}
                >
                  <span>{s.question}</span>
                  <small className={`lab-stop ${stopTone(s.stop_reason)}`}>
                    {s.stop_reason || STATUS_TEXT[s.status]}
                  </small>
                </button>
                <button
                  type="button"
                  className="lab-del"
                  aria-label={`세션 삭제: ${s.question}`}
                  title="삭제"
                  disabled={busy && session?.id === s.id}
                  onClick={() => removeSession(s)}
                >
                  <Trash2 size={13} />
                </button>
              </li>
            ))}
          </ul>
          <h3>저장한 쿼리</h3>
          <ul className="lab-list lab-list-scroll">
            {saved.length === 0 && <li className="lab-empty">결과 화면에서 저장할 수 있습니다.</li>}
            {saved.map((q) => (
              <li key={q.id}>
                <button onClick={() => setQuestion(q.question)} title={q.sql}>
                  <span>{q.title}</span>
                  <small>{q.question}</small>
                </button>
              </li>
            ))}
          </ul>
        </aside>
        <section className="lab-main">
          <form
            className="lab-ask-form"
            onSubmit={(e) => {
              e.preventDefault();
              const q = question.trim();
              if (!q) return;
              setQuestion("");
              drive(lab.create(q, mode));
            }}
          >
            <textarea
              aria-label="SQL 질문"
              placeholder="예: 점포별 매출 합계를 알려줘"
              value={question}
              maxLength={2000}
              rows={2}
              onChange={(e) => setQuestion(e.target.value)}
            />
            <button className="primary" type="submit" disabled={busy || !question.trim()}>
              <Play size={14} /> 질문 실행
            </button>
          </form>
          {busy && startedAt !== null ? (
            <p className="lab-run-time" role="status">
              <Timer size={13} /> 에이전트 수행 중 <Elapsed since={startedAt} label="에이전트 수행 경과 시간" />
            </p>
          ) : (
            lastMs !== null && (
              <p className="lab-run-time" aria-label="에이전트 수행 시간">
                <Timer size={13} /> 에이전트 수행 시간 {seconds(lastMs)}
              </p>
            )
          )}
          <div className="lab-examples">
            {EXAMPLES.map((q) => (
              <button key={q} className="outline" onClick={() => setQuestion(q)}>
                {q}
              </button>
            ))}
          </div>
          {error && (
            <p className="lab-error" role="alert">
              {error}
            </p>
          )}
          {!session && (
            <div className="lab-welcome">
              <Bot size={26} />
              <p>
                질문하면 에이전트가 <b>뷰 목록 → 컬럼 확인 → SQL 검증</b>을 거쳐
                실행할 SQL을 보여 줍니다. 실행은 <b>승인한 뒤에만</b> 합니다.
              </p>
            </div>
          )}
          {session && (
            <>
              <ol className="lab-timeline" aria-label="대화와 단계">
                {session.timeline.map((t, i) =>
                  t.kind === "tool" ? (
                    <Step key={t.call_id} item={t} />
                  ) : (
                    <li key={i} className={`lab-msg ${t.kind}`}>
                      {t.kind === "question" ? "질문 · " : t.kind === "answer" ? "답변 · " : "정지 · "}
                      {t.text}
                    </li>
                  ),
                )}
                {busy && (
                  <li className="lab-working" role="status">
                    에이전트가 다음 도구를 고르고 있습니다…{" "}
                    {startedAt !== null && <Elapsed since={startedAt} label="단계 경과 시간" />}
                  </li>
                )}
              </ol>
              <TraceView trace={session.trace} stopReason={session.stop_reason} events={session.events} />
            </>
          )}
        </section>
        <section className="lab-right">
          {session?.status === "running" && !busy && (
            // 만든 직후 새로 고침·연결 끊김 등으로 step이 이어지지 못한 세션을 다시 진행한다.
            <section className="lab-card lab-resume" aria-label="이어서 실행">
              <h3>
                <RotateCw size={15} /> 실행이 도중에 멈춘 세션입니다
              </h3>
              <p className="lab-note">
                {session.turns}턴까지 진행되었습니다.{" "}
                {session.mode === "live"
                  ? "이어서 실행하면 실제 AI를 호출해 비용이 듭니다."
                  : "샘플 시연 모드라 비용이 없습니다."}
              </p>
              <div className="lab-actions">
                <button className="primary" onClick={() => drive(Promise.resolve(session))}>
                  <Play size={14} /> 이어서 실행
                </button>
              </div>
            </section>
          )}
          {session && pending?.name === "run_sql" && (
            <SqlCard
              key={pending.call_id}
              pending={pending}
              busy={busy}
              onDecide={(ok, sql) => drive(lab.approve(session, pending.call_id, ok, sql))}
            />
          )}
          {session && pending?.name === "ask_user" && (
            <AskCard
              pending={pending}
              busy={busy}
              onAnswer={(o) => drive(lab.answer(session, pending.call_id, o))}
            />
          )}
          {session?.answer && (
            <section className="lab-card lab-answer" aria-label="답변">
              <div className="lab-card-head">
                <h3>답변</h3>
                <span className={`lab-stop ${stopTone(session.stop_reason)}`}>{session.stop_reason}</span>
              </div>
              <Answer text={session.answer} held={session.held} />
              {session.answer_warning && <p className="lab-held-note">검증 필요: {session.answer_warning}</p>}
              <p className="lab-answer-time" aria-label="답변 소요 시간">
                <Timer size={12} /> 에이전트 처리 시간{" "}
                {seconds(session.trace.reduce((a, t) => a + t.ms + (t.tool_ms || 0), 0))}
                {lastMs !== null && ` · 이번 응답 대기 ${seconds(lastMs)}`}
                <small> (모델·도구 실행 합계, 승인 대기 제외)</small>
              </p>
              {session.held.length > 0 && (
                <p className="lab-held-note">
                  보류: 근거에 없는 숫자 {session.held.join(", ")} — 실행 결과와 대조하세요.
                </p>
              )}
            </section>
          )}
          {session?.results.map((r) => (
            <section className="lab-card" key={r.id} aria-label="결과">
              <div className="lab-card-head">
                <h3>실행 결과</h3>
                <button
                  className="outline"
                  onClick={() =>
                    lab
                      .save(session.question.slice(0, 40), session.question, r.sql)
                      .then(() => {
                        setNotice("저장한 쿼리에 추가했습니다.");
                        refreshLists();
                      })
                      .catch((e) => setError(e.message))
                  }
                >
                  <Save size={13} /> 정답으로 저장
                </button>
              </div>
              <ResultView result={r} />
            </section>
          ))}
          {notice && <p className="lab-note" role="status">{notice}</p>}
          {!session && (
            <section className="lab-card lab-guard">
              <h3>안전장치</h3>
              <ul>
                <li>입력 게이트: 개인정보·데이터 변경 요청은 모델 호출 전에 차단</li>
                <li>sqlguard: 단일 SELECT, lab.v_* 뷰와 허용 함수만</li>
                <li>승인 게이트: run_sql은 사람이 승인해야 실행</li>
                <li>DB 권한: lab_reader · 읽기 전용 · 5초 · 500행</li>
                <li>출력 게이트: 결과에 없는 숫자는 빨간색으로 보류</li>
              </ul>
            </section>
          )}
        </section>
      </div>
    </div>
  );
}
