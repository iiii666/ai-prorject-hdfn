import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Check,
  CircleCheck,
  ClipboardCopy,
  FlaskConical,
  History,
  Lightbulb,
  RefreshCw,
  Save,
  Search,
  XCircle,
} from "lucide-react";
import { request, type ColumnRef } from "./api";
import { timestamp } from "./components";

type ChangeKind = "add" | "drop" | "rename" | "type" | "views_dropped" | "table_dropped";
type Change = {
  key: string;
  kind: ChangeKind;
  origin: "detected" | "planned";
  asset: string;
  column: string;
  before?: { name: string; type: string };
  after?: { name: string; type: string };
  views?: string[];
  review?: Review | null;
};
type Rehearsal = {
  ok: boolean;
  executed: number;
  statements: number;
  error: { index: number; message: string } | null;
  failed: string | null;
  at: string;
};
type Option = {
  id: string;
  action: string;
  title: string;
  description: string;
  steps: string[];
  sql: string;
  sqlBy: "rules" | "ai" | null;
  rehearsal?: Rehearsal;
  applyError?: { at: string; message: string; index: number; failed: string };
};
type Proposal = {
  mode: "rules" | "ai";
  summary: string;
  risk: "high" | "medium" | "low";
  recommended: string;
  reason: string;
  options: Option[];
  extra: { title: string; detail: string }[];
  notes: string[];
  checked?: { asset: string; uses: boolean }[];
  warnings?: string[];
  aiError?: string;
  impact: {
    lineage: (ColumnRef & { kind: "copy" | "derived"; depth: number; viaDerived: boolean })[];
    views: string[];
    rebuild: string[];
    tableViews: string[];
    fkIn: ColumnRef[];
    fkOut: ColumnRef | null;
  } | null;
};
type Review = {
  id: string;
  key: string;
  origin: "detected" | "planned";
  change: Change;
  proposal: Proposal;
  decision: {
    status: string;
    option: string | null;
    title: string | null;
    executed?: number;
    note: string;
    at: string;
  } | null;
  status: "proposed" | "applied" | "waiting";
  createdAt: string;
  updatedAt: string;
};
type State = {
  baselineAt: string;
  baselineCreated: boolean;
  ai: { configured: boolean; model: string };
  changes: Change[];
  reviews: Review[];
  tables: { id: string; columns: { name: string; type: string; label: string }[] }[];
};

const KIND: Record<ChangeKind, string> = {
  add: "컬럼 추가",
  drop: "컬럼 삭제",
  rename: "컬럼명 변경",
  type: "타입 변경",
  views_dropped: "뷰 삭제",
  table_dropped: "테이블 삭제",
};
const ACTION: Record<string, string> = {
  adapt: "맞춰 변경",
  propagate: "뒤 테이블 반영",
  drop_together: "함께 삭제",
  keep: "유지",
  revert: "되돌림",
  custom: "AI 추가안",
};
const RISK = { high: "위험 높음", medium: "주의", low: "낮음" };
const TYPE_PICKS = ["bigint", "integer", "numeric(20)", "numeric(12,2)", "varchar(40)", "varchar(255)", "text", "date", "timestamp"];
const STATUS = { proposed: "결정 대기", applied: "반영 완료", waiting: "대기 중" };

const post = <T,>(path: string, body: unknown) =>
  request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

function describe(c: Change) {
  if (c.kind === "views_dropped") return (c.views || []).join(", ");
  if (c.kind === "table_dropped") return c.asset;
  return `${c.asset}.${c.column}`;
}
/** "원천 테이블 orders의 status 컬럼 타입이 varchar(20)에서 varchar(40)(으)로 바뀌었습니다." */
function sentence(c: Change) {
  const done = c.origin === "planned" ? "바꾸려고 합니다" : "바뀌었습니다";
  switch (c.kind) {
    case "type":
      return `원천 테이블 ${c.asset}의 ${c.column} 컬럼 타입이 ${c.before?.type}에서 ${c.after?.type}(으)로 ${done}.`;
    case "rename":
      return `원천 테이블 ${c.asset}의 ${c.before?.name} 컬럼 이름이 ${c.after?.name}(으)로 ${done}.`;
    case "add":
      return `원천 테이블 ${c.asset}에 ${c.column}(${c.after?.type}) 컬럼이 ${c.origin === "planned" ? "추가될 예정입니다" : "추가됐습니다"}.`;
    case "drop":
      return `원천 테이블 ${c.asset}에서 ${c.column}(${c.before?.type}) 컬럼이 ${c.origin === "planned" ? "삭제될 예정입니다" : "삭제됐습니다"}.`;
    case "views_dropped":
      return `뷰 ${(c.views || []).join(", ")}가 삭제됐습니다.`;
    default:
      return `테이블 ${c.asset}가 삭제됐습니다.`;
  }
}
function detail(c: Change) {
  if (c.kind === "type") return `${c.before?.type} → ${c.after?.type}`;
  if (c.kind === "rename") return `${c.before?.name} → ${c.after?.name}`;
  if (c.kind === "add") return c.after?.type || "";
  if (c.kind === "drop") return c.before?.type || "";
  return "";
}

export default function SchemaChanges({
  revision,
  onOpenLineage,
}: {
  revision: number;
  onOpenLineage: (asset: string) => void;
}) {
  const [reload, setReload] = useState(0);
  // Unlike useApi, the previous result stays on screen while refreshing, so
  // the periodic check does not reset an open review.
  const [state, setState] = useState<{ data: State | null; loading: boolean; error: string }>({
    data: null,
    loading: true,
    error: "",
  });
  useEffect(() => {
    const controller = new AbortController();
    request<State>("/api/schema-changes", { signal: controller.signal })
      .then((data) => setState({ data, loading: false, error: "" }))
      .catch((e) => {
        if (!controller.signal.aborted) setState((s) => ({ ...s, loading: false, error: e.message }));
      });
    return () => controller.abort();
  }, [revision, reload]);
  const [active, setActive] = useState<Review | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  const analyze = (body: object) =>
    run("analyze", async () => {
      setActive(await post<Review>("/api/schema-changes/analyze", body));
      setReload((v) => v + 1);
    });
  // A newly detected change is analyzed without being asked, once per page
  // visit; an earlier review of it is opened instead.
  const tried = useRef(new Set<string>());
  useEffect(() => {
    const changes = state.data?.changes || [];
    if (busy) return;
    // A change nobody has looked at yet comes first, even over an open review.
    const fresh = changes.find((c) => !c.review && !tried.current.has(c.key));
    if (fresh) {
      tried.current.add(fresh.key);
      analyze({ key: fresh.key });
      return;
    }
    const pending = changes.find((c) => c.review && c.review.status !== "applied");
    if (pending && !active) setActive(pending.review!);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.data, busy, active]);
  // Keep watching the source tables while the page is open.
  useEffect(() => {
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") setReload((v) => v + 1);
    }, 30000);
    return () => clearInterval(timer);
  }, []);

  if (state.loading && !state.data)
    return (
      <div className="loading-panel" role="status">
        기준 스냅샷과 현재 DB 구조를 비교하고 있습니다…
      </div>
    );
  if (!state.data)
    return (
      <div className="loading-panel" role="alert">
        <p>{state.error}</p>
        <button className="primary" onClick={() => setReload((v) => v + 1)}>
          다시 조회
        </button>
      </div>
    );
  const data = state.data;

  return (
    <div className="sc-page">
      <div className="sc-left">
        <section className="panel sc-panel">
          <div className="panel-head">
            <h2>감지된 변경</h2>
            <div className="sc-head-actions">
              <button className="outline" onClick={() => setReload((v) => v + 1)} disabled={!!busy}>
                <RefreshCw size={13} /> 다시 확인
              </button>
              <button
                className="outline"
                disabled={!!busy}
                onClick={() => {
                  if (
                    confirm(
                      "현재 DB 구조를 새 기준으로 저장합니다. 지금 감지된 변경은 목록에서 사라집니다(검토 기록은 남습니다). 계속할까요?",
                    )
                  )
                    run("baseline", async () => {
                      await post("/api/schema-changes/baseline", {});
                      setReload((v) => v + 1);
                    });
                }}
              >
                <Save size={13} /> 현재 구조를 기준으로 저장
              </button>
            </div>
          </div>
          <div className="sc-body">
            <p className="sc-meta">
              기준 스냅샷 {timestamp(data.baselineAt)}
              {data.baselineCreated && " · 처음 열어서 지금 구조를 기준으로 저장했습니다."}
              <br />
              원천 테이블의 컬럼 추가·삭제·이름 변경·타입 변경과 삭제된 뷰를 기준과 비교해 찾습니다. 변경이
              감지되면 에이전트가 바로 뒤에 이어지는 테이블 영향을 분석하고, 어떻게 할지 묻습니다. 고르기 전에는 아무것도
              실행하지 않습니다.
            </p>
            {data.changes.length > 0 && (
              <p className="sc-alert">
                <AlertTriangle size={14} /> 원천 테이블 변경 {data.changes.length}건이 감지됐습니다.
              </p>
            )}
            {data.changes.length ? (
              <ul className="sc-changes">
                {data.changes.map((c) => (
                  <li key={c.key} className={active?.key === c.key ? "active" : ""}>
                    <span className={`sc-kind ${c.kind}`}>{KIND[c.kind]}</span>
                    <div>
                      <code>
                        {describe(c)}
                        {detail(c) && <em> {detail(c)}</em>}
                      </code>
                      <small>{sentence(c)}</small>
                    </div>
                    {c.review ? (
                      <button className="outline sc-small" onClick={() => setActive(c.review!)}>
                        {STATUS[c.review.status]} · 보기
                      </button>
                    ) : (
                      <span className="sc-status">분석 대기</span>
                    )}
                    <button
                      className="text-button"
                      disabled={!!busy}
                      title="AI 에이전트에게 다시 분석을 맡깁니다"
                      onClick={() => analyze({ key: c.key })}
                    >
                      <RefreshCw size={12} /> 다시 분석
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="sc-empty">
                <CircleCheck size={14} /> 기준 이후 원천 테이블 구조가 바뀌지 않았습니다.
              </p>
            )}
          </div>
        </section>

        <PlannedForm tables={data.tables} busy={!!busy} onSubmit={(planned) => analyze({ planned })} />

        {data.reviews.length > 0 && (
          <section className="panel sc-panel">
            <div className="panel-head">
              <h2>
                <History size={14} /> 최근 검토
              </h2>
            </div>
            <ul className="sc-reviews">
              {data.reviews.slice(0, 10).map((r) => (
                <li key={r.id}>
                  <button className={active?.id === r.id ? "active" : ""} onClick={() => setActive(r)}>
                    <span className={`sc-kind ${r.change.kind}`}>{KIND[r.change.kind]}</span>
                    <code>{describe(r.change)}</code>
                    <span className={`sc-status ${r.status}`}>{STATUS[r.status]}</span>
                    <small>
                      {r.origin === "planned" ? "변경 예정" : "감지"} · {timestamp(r.updatedAt)}
                    </small>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>

      <div className="sc-right">
        {error && (
          <p className="sc-error" role="alert">
            <XCircle size={14} /> {error}
          </p>
        )}
        {busy === "analyze" ? (
          <div className="panel sc-panel sc-placeholder" role="status">
            <Bot size={22} />
            <p>
              {data.ai.configured
                ? "AI 에이전트가 뒤에 이어지는 테이블 영향을 검토하고 대응안을 작성하고 있습니다…"
                : "리니지로 뒤에 이어지는 테이블 영향을 계산하고 대응안을 만들고 있습니다…"}
            </p>
          </div>
        ) : active ? (
          <ReviewPanel
            key={active.id}
            review={active}
            busy={busy}
            run={run}
            onChange={(r) => {
              setActive(r);
              setReload((v) => v + 1);
            }}
            onOpenLineage={onOpenLineage}
          />
        ) : (
          <div className="panel sc-panel sc-placeholder">
            <Bot size={22} />
            <p>
              원천 테이블 변경이 감지되면 에이전트가 자동으로 뒤에 이어지는 테이블 영향을 분석해 여기서 어떻게 할지 묻습니다.
              <br />
              바꾸기 전에 미리 보려면 왼쪽 <strong>변경 예정 검토</strong>를 쓰세요.
            </p>
            <small>
              {data.ai.configured
                ? `AI 에이전트: OpenAI ${data.ai.model}`
                : "OpenAI 키가 없어 규칙 기반 대응안만 제시합니다. .env에 OPENAI_API_KEY를 넣으면 AI 설명·추천·추가 제안이 붙습니다."}
            </small>
          </div>
        )}
      </div>
    </div>
  );
}

function PlannedForm({
  tables,
  busy,
  onSubmit,
}: {
  tables: State["tables"];
  busy: boolean;
  onSubmit: (planned: { asset: string; column: string; kind: string; to: string }) => void;
}) {
  const [asset, setAsset] = useState(tables.find((t) => t.id === "orders")?.id || tables[0]?.id || "");
  const [kind, setKind] = useState("type");
  const [column, setColumn] = useState("");
  const [to, setTo] = useState("");
  const columns = useMemo(() => tables.find((t) => t.id === asset)?.columns || [], [tables, asset]);
  useEffect(() => {
    if (kind !== "add" && !columns.some((c) => c.name === column)) setColumn(columns[0]?.name || "");
  }, [columns, column, kind]);
  const current = columns.find((c) => c.name === column);
  const missing =
    kind === "add" && !column.trim()
      ? "새 컬럼명을 입력하세요."
      : kind !== "drop" && !to.trim()
        ? kind === "rename"
          ? "새 이름을 입력하세요."
          : "새 타입을 입력하거나 아래에서 고르세요."
        : "";
  return (
    <section className="panel sc-panel">
      <div className="panel-head">
        <h2>변경 예정 검토</h2>
      </div>
      <form
        className="sc-form"
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit({ asset, column, kind, to });
        }}
      >
        <p className="sc-meta">바꾸기 전에 뒤에 이어지는 테이블 영향과 대응안을 먼저 받아 봅니다. DB는 바뀌지 않습니다.</p>
        <label>
          원천 테이블
          <select value={asset} onChange={(e) => setAsset(e.target.value)}>
            {tables.map((t) => (
              <option key={t.id}>{t.id}</option>
            ))}
          </select>
        </label>
        <label>
          변경 종류
          <select
            value={kind}
            onChange={(e) => {
              setKind(e.target.value);
              setTo("");
              if (e.target.value === "add") setColumn("");
            }}
          >
            <option value="type">타입 변경</option>
            <option value="rename">컬럼명 변경</option>
            <option value="drop">컬럼 삭제</option>
            <option value="add">컬럼 추가</option>
          </select>
        </label>
        <label>
          {kind === "add" ? "새 컬럼명" : "컬럼"}
          {kind === "add" ? (
            <input value={column} onChange={(e) => setColumn(e.target.value)} placeholder="예: coupon_code" />
          ) : (
            <select value={column} onChange={(e) => setColumn(e.target.value)}>
              {columns.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.name}
                  {c.label ? ` · ${c.label}` : ""} ({c.type})
                </option>
              ))}
            </select>
          )}
        </label>
        {kind !== "drop" && (
          <label>
            <span>
              {kind === "rename" ? "새 이름" : "새 타입"}
              {kind !== "add" && current && (
                <small className="sc-current">
                  현재 {kind === "rename" ? "이름" : "타입"}: <code>{kind === "rename" ? current.name : current.type}</code>
                </small>
              )}
            </span>
            <input
              value={to}
              onChange={(e) => setTo(e.target.value)}
              placeholder={kind === "rename" ? "예: order_status" : "예: numeric(20), varchar(40), date"}
            />
          </label>
        )}
        {(kind === "type" || kind === "add") && (
          <div className="sc-type-picks" aria-label="자주 쓰는 타입">
            {TYPE_PICKS.filter((t) => t !== current?.type || kind === "add").map((t) => (
              <button type="button" key={t} className={to === t ? "active" : ""} onClick={() => setTo(t)}>
                {t}
              </button>
            ))}
          </div>
        )}
        <button className="primary" disabled={busy || !!missing}>
          <Search size={13} /> 영향 분석 · 대응안 받기
        </button>
        {missing && !busy && <small className="sc-form-hint">{missing}</small>}
      </form>
    </section>
  );
}

function ReviewPanel({
  review,
  busy,
  run,
  onChange,
  onOpenLineage,
}: {
  review: Review;
  busy: string;
  run: (label: string, fn: () => Promise<void>) => Promise<void>;
  onChange: (r: Review) => void;
  onOpenLineage: (asset: string) => void;
}) {
  const { change, proposal: p } = review;
  const [choice, setChoice] = useState(review.decision?.option || p.recommended);
  const [note, setNote] = useState(review.decision?.note || "");
  const [copied, setCopied] = useState("");
  const chosen = p.options.find((o) => o.id === choice);
  const decided = review.status === "applied";
  const statements = chosen?.sql ? chosen.sql.split(/;\s*\n|;\s*$/).filter((s) => s.trim()).length : 0;
  const asset = (id: string) => (
    <button className="sc-asset" onClick={() => onOpenLineage(id)} title="리니지에서 보기">
      {id}
    </button>
  );
  const impact = p.impact;
  return (
    <section className="panel sc-panel sc-review">
      <div className="sc-review-head">
        <div className="sc-tags">
          <span className={`sc-kind ${change.kind}`}>{KIND[change.kind]}</span>
          <span className="sc-origin">{review.origin === "planned" ? "변경 예정" : "감지된 변경"}</span>
          <span className={`sc-risk ${p.risk}`}>{RISK[p.risk]}</span>
          <span className={`sc-mode ${p.mode}`}>
            {p.mode === "ai" ? (
              <>
                <Bot size={11} /> AI 에이전트
              </>
            ) : (
              "규칙 기반"
            )}
          </span>
          <span className={`sc-status ${review.status}`}>{STATUS[review.status]}</span>
        </div>
        <h2>
          <code>{describe(change)}</code> <small>{detail(change)}</small>
        </h2>
        <p className="sc-what">{sentence(change)}</p>
        <p className="sc-summary">{p.summary}</p>
        {p.reason && (
          <p className="sc-reason">
            <strong>추천 이유</strong> {p.reason}
          </p>
        )}
        {p.aiError && (
          <p className="sc-warn">
            <AlertTriangle size={13} /> {p.aiError} 규칙 기반 대응안을 표시합니다.
          </p>
        )}
        {(p.warnings || []).map((w) => (
          <p key={w} className="sc-warn">
            <AlertTriangle size={13} /> {w}
          </p>
        ))}
      </div>

      {impact && (
        <div className="sc-impact">
          <h3>뒤에 이어지는 테이블 영향</h3>
          <div className="sc-impact-grid">
            <div>
              <strong>{impact.lineage.length}</strong>
              <span>이어받는 뒤 테이블 컬럼</span>
            </div>
            <div>
              <strong>{impact.views.length}</strong>
              <span>참조하는 뷰</span>
            </div>
            <div>
              <strong>{impact.rebuild.length}</strong>
              <span>다시 만들 뷰(타입 변경 시)</span>
            </div>
            <div>
              <strong>{impact.fkIn.length}</strong>
              <span>가리키는 외래 키</span>
            </div>
          </div>
          {impact.lineage.length > 0 && (
            <ul className="sc-path">
              {impact.lineage.map((l) => (
                <li key={`${l.asset}.${l.column}`} style={{ paddingLeft: (l.depth - 1) * 14 }}>
                  <span className={`sc-flow ${l.kind}`}>{l.kind === "copy" ? "가져옴" : "계산"}</span>→{" "}
                  {asset(l.asset)}.{l.column}
                </li>
              ))}
            </ul>
          )}
          {impact.fkIn.length > 0 && (
            <p className="sc-line">
              외래 키: {impact.fkIn.map((f) => <span key={`${f.asset}.${f.column}`}>{asset(f.asset)}.{f.column} </span>)}
            </p>
          )}
          {change.kind === "add" && impact.tableViews.length > 0 && (
            <p className="sc-line">이 테이블을 직접 읽는 뷰: {impact.tableViews.map((v) => <span key={v}>{asset(v)} </span>)}</p>
          )}
        </div>
      )}
      {p.notes.length > 0 && (
        <ul className="sc-notes">
          {p.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}

      <div className="sc-options" role="radiogroup" aria-label="대응안">
        <h3>대응안</h3>
        {p.options.map((o) => (
          <div key={o.id} className={`sc-option ${choice === o.id ? "chosen" : ""}`}>
            <label className="sc-option-head">
              <input
                type="radio"
                name={`option-${review.id}`}
                checked={choice === o.id}
                disabled={decided}
                onChange={() => setChoice(o.id)}
              />
              <span className="sc-action">{ACTION[o.action] || o.action}</span>
              <strong>{o.title}</strong>
              {o.id === p.recommended && <span className="sc-recommend">추천</span>}
            </label>
            <p>{o.description}</p>
            {o.steps.length > 0 && (
              <ol className="sc-steps">
                {o.steps.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ol>
            )}
            {o.sql ? (
              <>
                <div className="sc-sql-head">
                  <span>SQL 초안 · {o.sqlBy === "ai" ? "AI 작성" : "규칙 생성"}</span>
                  <button
                    className="text-button"
                    onClick={() => {
                      navigator.clipboard?.writeText(o.sql);
                      setCopied(o.id);
                      setTimeout(() => setCopied(""), 1500);
                    }}
                  >
                    <ClipboardCopy size={12} /> {copied === o.id ? "복사됨" : "복사"}
                  </button>
                  <button
                    className="outline sc-small"
                    disabled={!!busy}
                    onClick={() =>
                      run(`rehearse:${o.id}`, async () => {
                        onChange(
                          await post<Review>(`/api/schema-changes/reviews/${review.id}/rehearse`, { option: o.id }),
                        );
                      })
                    }
                  >
                    <FlaskConical size={12} /> {busy === `rehearse:${o.id}` ? "리허설 중…" : "리허설(롤백 검증)"}
                  </button>
                </div>
                <pre className="sc-sql">{o.sql}</pre>
                {o.rehearsal && (
                  <p className={`sc-rehearsal ${o.rehearsal.ok ? "ok" : "fail"}`}>
                    {o.rehearsal.ok ? (
                      <>
                        <Check size={13} /> 문장 {o.rehearsal.statements}개가 모두 실행됐고 롤백했습니다. DB는 바뀌지 않았습니다.
                      </>
                    ) : (
                      <>
                        <XCircle size={13} /> {o.rehearsal.error!.index + 1}번째 문장에서 실패하고 롤백했습니다:{" "}
                        {o.rehearsal.error!.message}
                        {o.rehearsal.failed && <code>{o.rehearsal.failed}</code>}
                      </>
                    )}
                    <small>{timestamp(o.rehearsal.at)}</small>
                  </p>
                )}
                {o.applyError && (
                  <p className="sc-rehearsal fail">
                    <XCircle size={13} /> 실행 중 {o.applyError.index + 1}번째 문장에서 실패해 전부 되돌렸습니다:{" "}
                    {o.applyError.message}
                    {o.applyError.failed && <code>{o.applyError.failed}</code>}
                    <small>{timestamp(o.applyError.at)}</small>
                  </p>
                )}
              </>
            ) : (
              <div className="sc-nosql">
                <strong>실행할 쿼리 없음</strong>
                {o.action !== "revert" && (p.checked || []).length > 0 ? (
                  <>
                    <span>
                      원천 테이블 바로 뒤에 이어지는 테이블을 확인한 결과, {change.column}을(를) 쓰는 곳이{" "}
                      {p.checked!.some((c) => c.uses) ? "있지만 이 대응안은 바꾸지 않습니다." : "없어 바꿀 것이 없습니다."}
                    </span>
                    <ul>
                      {p.checked!.map((c) => (
                        <li key={c.asset}>
                          {asset(c.asset)} — {c.uses ? `${change.column} 사용` : `${change.column} 안 씀`}
                        </li>
                      ))}
                    </ul>
                  </>
                ) : (
                  <span>이 대응안은 DB를 바꾸지 않고 결정만 기록합니다.</span>
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      {p.extra.length > 0 && (
        <div className="sc-extra">
          <h3>
            <Lightbulb size={14} /> AI 추가 제안
          </h3>
          <ul>
            {p.extra.map((x) => (
              <li key={x.title}>
                <strong>{x.title}</strong>
                <span>{x.detail}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="sc-decision">
        <h3>어떻게 진행할까요?</h3>
        {decided && review.decision ? (
          <p className="sc-decided applied">
            <CircleCheck size={14} />
            <span>
              <strong>{review.decision.title}</strong>(으)로 진행했습니다.{" "}
              {review.decision.executed
                ? `SQL ${review.decision.executed}개 문장을 한 트랜잭션으로 실행했습니다.`
                : "실행한 SQL은 없습니다."}{" "}
              변경은 기준 스냅샷에 반영돼 감지 목록에서 빠집니다.
            </span>
            {review.decision.note && <span>메모: {review.decision.note}</span>}
            <small>{timestamp(review.decision.at)}</small>
          </p>
        ) : (
          <>
            {review.status === "waiting" && review.decision && (
              <p className="sc-decided waiting">
                {timestamp(review.decision.at)}에 대기로 두었습니다. 준비되면 아래에서 진행하세요.
                {review.decision.note && <span>메모: {review.decision.note}</span>}
              </p>
            )}
            <p className="sc-ask">
              {chosen ? (
                <>
                  <strong>"{chosen.title}"</strong>을(를) 고르셨습니다.{" "}
                  {statements
                    ? `진행하면 SQL ${statements}개 문장을 한 트랜잭션으로 실행합니다. 하나라도 실패하면 전부 되돌립니다.`
                    : "실행할 SQL 없이 이 결정만 기록하고 변경을 받아들입니다."}
                </>
              ) : (
                "위에서 대응안을 고르세요."
              )}
            </p>
            <textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={500}
              placeholder="메모(선택): 진행 사유, 확인할 리포트, 대기 사유 등"
            />
            <div className="sc-decision-actions">
              <button
                className="primary"
                disabled={!!busy || !chosen}
                onClick={() => {
                  if (
                    statements &&
                    !confirm(
                      `"${chosen!.title}"을(를) 실제 DB에 실행합니다.\n\nSQL ${statements}개 문장 · 한 트랜잭션 · 실패 시 전부 되돌림\n공용 DB라 팀원 모두에게 반영됩니다. 진행할까요?`,
                    )
                  )
                    return;
                  run("apply", async () => {
                    onChange(
                      await post<Review>(`/api/schema-changes/reviews/${review.id}/apply`, { option: choice, note }),
                    );
                  });
                }}
              >
                <Check size={13} /> {busy === "apply" ? "실행 중…" : chosen ? "이 안으로 진행" : "대응안을 고르세요"}
              </button>
              <button
                className="outline"
                disabled={!!busy}
                onClick={() =>
                  run("wait", async () => {
                    onChange(await post<Review>(`/api/schema-changes/reviews/${review.id}/wait`, { note }));
                  })
                }
              >
                지금은 대기
              </button>
            </div>
            <p className="sc-hint">
              실행 전에 결과가 궁금하면 대응안의 <strong>리허설</strong>로 미리 돌려 볼 수 있습니다(실행 후 롤백).
            </p>
          </>
        )}
      </div>
    </section>
  );
}
