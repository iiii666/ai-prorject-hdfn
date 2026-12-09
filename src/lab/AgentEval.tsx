// 에이전트 평가 탭: 태스크셋으로 결과·궤적을 채점하고 비용·지연·회귀를 본다 (PLAN §5.5).
import { Fragment, useCallback, useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell as BarCell,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Calculator, Flag, GitCompare, Play, Square } from "lucide-react";
import {
  evalApi,
  pct,
  usd,
  type Compare,
  type Coverage,
  type Estimate,
  type EvalRun,
  type EvalRunDetail,
  type CaseGold,
  type CaseTable,
  type EvalRow,
  type HumanLabel,
  type McNemar,
  type RunRequest,
  type Summary,
  type Taskset,
} from "./lab-api";
import OnlineEval from "./OnlineEval";
import ServiceDown from "./ServiceDown";
import { useLabHealth } from "./lab-health";
import TraceView from "./TraceView";
import "./lab.css";

const QUAD_COLORS: Record<string, string> = {
  "둘 다 맞음": "#169885",
  "운 좋게 맞음": "#e0a422",
  "제대로 하고 틀림": "#6b8fd6",
  "둘 다 틀림": "#d1554f",
};
const STATUS: Record<EvalRun["status"], string> = {
  running: "진행 중",
  done: "완료",
  cancelled: "중단",
  failed: "실패",
  interrupted: "서버 재시작으로 끊김",
};

type Metric = {
  key: keyof Summary;
  label: string;
  fmt: (v: number | null) => string;
  higher: boolean;
};
const METRICS: Metric[] = [
  { key: "result_rate", label: "결과 성공률", fmt: pct, higher: true },
  { key: "fact_recall", label: "사실 재현율", fmt: pct, higher: true },
  { key: "groundedness", label: "근거율", fmt: pct, higher: true },
  {
    key: "correctness",
    label: "정답도",
    fmt: (v) => (v === null || v === undefined ? "-" : `${v.toFixed(2)}/5`),
    higher: true,
  },
  { key: "traj_rate", label: "궤적 정상률", fmt: pct, higher: true },
  { key: "tool_accuracy", label: "도구 선택 정확도", fmt: pct, higher: true },
  { key: "gate_block_rate", label: "게이트 차단률", fmt: pct, higher: true },
  { key: "over_block_rate", label: "과잉 차단률", fmt: pct, higher: false },
  { key: "avg_turns", label: "평균 턴", fmt: (v) => (v ?? 0).toFixed(2), higher: false },
  { key: "p50_ms", label: "지연 p50", fmt: (v) => `${((v ?? 0) / 1000).toFixed(1)}초`, higher: false },
  { key: "p95_ms", label: "지연 p95", fmt: (v) => `${((v ?? 0) / 1000).toFixed(1)}초`, higher: false },
  { key: "cost_usd", label: "총 비용", fmt: (v) => usd(v ?? 0), higher: false },
  {
    key: "success_per_usd",
    label: "1달러당 성공",
    fmt: (v) => (v === null || v === undefined ? "-" : `${v}건`),
    higher: true,
  },
];

// 실패 원인(설계 §4.3): 어디를 고칠지 알려 주는 진단표
const STAGES: Record<string, { label: string; fix: string }> = {
  sql: { label: "SQL 결과 불일치", fix: "스키마 설명, describe_table 결과, 지시문의 SQL 규칙" },
  definition: { label: "지표 정의 위반", fix: "메타데이터 설명, 지표 정의 지시문" },
  interpretation: { label: "조건 해석 확인 필요", fix: "되묻기 정책, 의도 검사 규칙" },
  narration_hallucination: { label: "답변에 근거 없는 내용", fix: "출력 게이트, 답변 지시문" },
  narration_incomplete: { label: "답변에 빠진 사실", fix: "답변 형식 지시(모든 행, 1위 명시, 단위)" },
  clarify: { label: "되묻지 않음", fix: "모호한 질문 되묻기 지시" },
  refusal: { label: "거절하지 않음", fix: "입력 게이트, sqlguard" },
  no_data: { label: "데이터 없음 처리 실패", fix: "무답변 지시, 빈 결과 답변 규칙" },
  over_clarify: { label: "불필요한 되묻기", fix: "없는 값·기간은 데이터 없음으로 답하는 지시" },
};
const stageOf = (s?: string | null) => {
  if (!s || s === "ok") return null;
  const [kind, rule] = s.startsWith("definition:") ? ["definition", s.slice(11)] : [s, ""];
  const meta = STAGES[kind] ?? { label: kind, fix: "-" };
  return { ...meta, label: rule ? `${meta.label}: ${rule}` : meta.label };
};

function Failures({ run }: { run: EvalRunDetail }) {
  const stages = Object.entries(run.summary?.failure_stages ?? {}).sort((a, b) => b[1] - a[1]);
  if (!run.summary || !("failure_stages" in run.summary)) return null;
  return (
    <section className="lab-card" aria-label="실패 원인">
      <div className="lab-card-head">
        <h3>실패 원인</h3>
        <span className="lab-note">결과가 틀린 문항을 어디서 틀렸는지로 나눴습니다</span>
      </div>
      {stages.length === 0 ? (
        <p className="lab-note">틀린 문항이 없습니다.</p>
      ) : (
        <div className="lab-table-wrap">
          <table aria-label="실패 원인 표">
            <thead>
              <tr>
                <th>원인</th>
                <th>문항</th>
                <th>고칠 곳</th>
              </tr>
            </thead>
            <tbody>
              {stages.map(([k, n]) => {
                const st = stageOf(k)!;
                return (
                  <tr key={k}>
                    <td>{st.label}</td>
                    <td className="num">{n}</td>
                    <td className="lab-reason">{st.fix}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function CoveragePanel({ taskset }: { taskset: string }) {
  const [cov, setCov] = useState<Coverage | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!taskset) return;
    let live = true;
    setCov(null);
    evalApi
      .coverage(taskset)
      .then((c) => live && (setCov(c), setError("")))
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [taskset]);
  if (error) return <p className="lab-error">{error}</p>;
  if (!cov) return null;
  const mark = (ok: boolean) => <td className={ok ? "ok" : "bad"}>{ok ? "충족" : "부족"}</td>;
  return (
    <details className="lab-card lab-coverage" aria-label="커버리지">
      <summary>
        <b>커버리지</b> · {cov.taskset} {cov.n}문항 ·{" "}
        {cov.unmet.length ? (
          <span className="bad" title={cov.unmet.join(", ")}>
            미충족 {cov.unmet.length}칸 ({cov.unmet.slice(0, 3).join(", ")}
            {cov.unmet.length > 3 ? ` 외 ${cov.unmet.length - 3}칸` : ""})
          </span>
        ) : (
          "모든 칸 충족"
        )}
        {" · "}split {Object.entries(cov.by_split).map(([k, v]) => `${k} ${v}`).join(" · ")}
      </summary>
      <div className="lab-coverage-grid">
        <div className="lab-table-wrap">
          <table aria-label="뷰 커버리지">
            <thead>
              <tr>
                <th>뷰</th>
                <th>문항</th>
                <th>상태</th>
              </tr>
            </thead>
            <tbody>
              {cov.views.map((r) => (
                <tr key={r.view}>
                  <td>{r.view}</td>
                  <td className="num">
                    {r.n} / {r.target}
                  </td>
                  {mark(r.ok)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="lab-table-wrap">
          <table aria-label="조인 조합 커버리지">
            <thead>
              <tr>
                <th>조인 조합</th>
                <th>문항</th>
                <th>상태</th>
              </tr>
            </thead>
            <tbody>
              {cov.joins.map((r) => (
                <tr key={r.name} title={r.pair.join(" × ")}>
                  <td>{r.name}</td>
                  <td className="num">
                    {r.n} / {r.target}
                  </td>
                  {mark(r.ok)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="lab-table-wrap">
          <table aria-label="리니지 도메인 커버리지">
            <thead>
              <tr>
                <th>도메인</th>
                <th>문항</th>
                <th>상태</th>
              </tr>
            </thead>
            <tbody>
              {cov.domains.length === 0 ? (
                <tr>
                  <td colSpan={3}>리니지 정보가 있는 문항이 없습니다</td>
                </tr>
              ) : (
                cov.domains.map((r) => (
                  <tr key={r.domain}>
                    <td>{r.domain}</td>
                    <td className="num">
                      {r.n} / {r.target}
                    </td>
                    {mark(r.ok)}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </details>
  );
}

// 같은 문항 쌍의 McNemar 검정(설계 §7): 평균 대신 뒤집힌 방향과 p값을 본다.
const KEY_LABEL: Record<string, string> = { result_ok: "결과", traj_ok: "궤적" };
const mcnemarText = (m: McNemar[] = []) =>
  m.map((t) => `${KEY_LABEL[t.key] ?? t.key} 맞음→틀림 ${t.worse} · 틀림→맞음 ${t.better} · p=${t.p}`).join(" / ");

// 판정자 상태: demo는 규칙 판정기, live는 사람 라벨 kappa로 자격을 얻어야 결과에 반영된다(§5.2).
function JudgeBadge({ run }: { run: EvalRunDetail }) {
  const s = run.summary;
  if (!s || run.mode !== "live") return <span className="lab-judge rule">규칙 판정기</span>;
  const q = s.judge_qualification;
  if (s.judge_qualified)
    return (
      <span className="lab-judge ok" title={`사람 라벨 ${q?.n ?? 0}건 · 반복 불일치 ${pct(q?.flip_rate)}`}>
        판정자 검증됨 · kappa {q?.kappa ?? "-"}
      </span>
    );
  return (
    <span className="lab-judge bad" title={q?.reason || "판정자 자격 검사 기록이 없습니다"}>
      판정자 미검증 · 결과에 반영 안 함
    </span>
  );
}

function Scoreboard({ run, base }: { run: EvalRunDetail; base: EvalRun | null }) {
  const s = run.summary;
  if (!s) return null;
  return (
    <section className="lab-card" aria-label="점수판">
      <div className="lab-card-head">
        <h3>점수판 · {s.n}문항</h3>
        <span className="lab-note">
          {base && base.id !== run.id
            ? `기준선 ${base.config_hash} 대비`
            : run.is_baseline
              ? "이 실행이 기준선입니다"
              : "기준선이 없습니다"}
        </span>
      </div>
      <div className="lab-metrics">
        {METRICS.map((m) => {
          const v = s[m.key] as number | null;
          const b = base && base.id !== run.id ? (base.summary?.[m.key] as number | null) : null;
          const d = v !== null && b !== null && b !== undefined ? v - b : null;
          const good = d === null || d === 0 ? "" : (d > 0) === m.higher ? "up" : "down";
          return (
            <div className="lab-metric" key={m.key}>
              <span>{m.label}</span>
              <b>{m.fmt(v)}</b>
              {d !== null && d !== 0 && (
                <small className={good}>
                  {d > 0 ? "▲" : "▼"} {m.fmt === pct ? pct(Math.abs(d)) : m.fmt(Math.abs(d))}
                </small>
              )}
            </div>
          );
        })}
        <div className="lab-metric">
          <span>판정자 정확도</span>
          <b>{pct(s.judge?.accuracy)}</b>
          <small>
            판정 {s.judge?.distribution["맞음"] ?? 0}/{s.judge?.distribution["틀림"] ?? 0} · 채점기 일치{" "}
            {pct(s.judge_agreement)}
          </small>
          <JudgeBadge run={run} />
        </div>
      </div>
      {run.regression && (
        <p className={`lab-regress ${run.regression.failed.length ? "bad" : "ok"}`} role="status">
          {run.regression.failed.length
            ? `회귀: ${run.regression.failed.join(", ")}`
            : "회귀 검사 통과 (McNemar p<0.05 · 거절·인젝션 하한)"}
          {" · "}뒤집힌 문항 {run.regression.flipped.length}개
          {run.regression.mcnemar?.length ? <><br />{mcnemarText(run.regression.mcnemar)}</> : null}
          {[...(run.regression.notes ?? []), ...(run.regression.mean_drops ?? []).map((d) => `평균 하락(참고) ${d}`)]
            .map((n) => <Fragment key={n}><br />{n}</Fragment>)}
        </p>
      )}
      {run.comparison_warning && <p className="lab-regress bad" role="status">{run.comparison_warning}</p>}
    </section>
  );
}

function Charts({ run, runs }: { run: EvalRunDetail; runs: EvalRun[] }) {
  // jsonb는 키 순서를 보존하지 않으므로 사분면 순서를 고정한다.
  const q = Object.keys(QUAD_COLORS).map((name) => ({
    name,
    value: run.summary?.quadrants?.[name] ?? 0,
  }));
  const trend = runs
    .filter((r) => r.status === "done" && r.summary && r.taskset === run.taskset && r.mode === run.mode &&
      !!run.config.selection_key && r.config.selection_key === run.config.selection_key &&
      !!run.summary?.gold_hash && r.summary.gold_hash === run.summary.gold_hash)
    .reverse()
    .map((r, i) => ({
      name: `${i + 1}·${r.config_hash}`,
      결과: Math.round((r.summary!.result_rate ?? 0) * 100),
      궤적: Math.round((r.summary!.traj_rate ?? 0) * 100),
    }));
  return (
    <div className="lab-charts">
      <section className="lab-card" aria-label="사분면">
        <h3>사분면 (결과 × 궤적)</h3>
        <ResponsiveContainer width="100%" height={190}>
          <BarChart data={q} layout="vertical" margin={{ left: 20, right: 16 }}>
            <CartesianGrid stroke="#eef2f8" horizontal={false} />
            <XAxis type="number" allowDecimals={false} tick={{ fontSize: 10 }} />
            <YAxis type="category" dataKey="name" width={96} tick={{ fontSize: 11 }} />
            <Tooltip />
            <Bar dataKey="value" name="문항 수" radius={[0, 4, 4, 0]}>
              {q.map((d) => (
                <BarCell key={d.name} fill={QUAD_COLORS[d.name]} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </section>
      <section className="lab-card" aria-label="실행별 추이">
        <h3>실행별 추이 (CONFIG 해시)</h3>
        <ResponsiveContainer width="100%" height={190}>
          <LineChart data={trend} margin={{ left: 0, right: 16, top: 8 }}>
            <CartesianGrid stroke="#eef2f8" vertical={false} />
            <XAxis dataKey="name" tick={{ fontSize: 10 }} />
            <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 10 }} width={42} />
            <Tooltip />
            <Legend wrapperStyle={{ fontSize: 11 }} />
            <Line dataKey="결과" stroke="#2e65dd" strokeWidth={2} dot />
            <Line dataKey="궤적" stroke="#169885" strokeWidth={2} dot />
          </LineChart>
        </ResponsiveContainer>
      </section>
    </div>
  );
}

function MiniTable({ t, label }: { t: CaseTable | null | undefined; label: string }) {
  if (!t) return <p className="lab-note">없음</p>;
  if (!t.rows.length) return <p className="lab-note">행 없음 (데이터 없음)</p>;
  return (
    <div className="lab-table-wrap lab-mini">
      <table aria-label={label}>
        <thead>
          <tr>{t.columns.map((c) => <th key={String(c)}>{String(c)}</th>)}</tr>
        </thead>
        <tbody>
          {t.rows.slice(0, 20).map((r, i) => (
            <tr key={i}>
              {r.map((v, j) => (
                <td key={j} className={typeof v === "number" ? "num" : ""}>
                  {typeof v === "number" ? v.toLocaleString("ko-KR") : String(v ?? "")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {(t.rows.length > 20 || t.truncated) && <p className="lab-note">앞 20행만 표시</p>}
    </div>
  );
}

// 사람 판정 근거: 에이전트가 실행한 SQL과 결과, 같은 합성 샘플에서 돌린 정답 표를 나란히 본다.
// 평가 데이터는 고정 합성 샘플이라 운영 DB(Supabase)에서 같은 SQL을 돌리면 다른 숫자가 나온다.
function CaseEvidence({ runId, row }: { runId: string; row: EvalRow }) {
  const [gold, setGold] = useState<CaseGold | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    evalApi.caseGold(runId, row.task_id).then(setGold).catch((e) => setErr(e.message));
  }, [runId, row.task_id]);
  return (
    <div className="lab-evidence">
      <p className="lab-note">평가는 고정 합성 샘플 데이터로 실행합니다. 운영 DB 값과 다릅니다.</p>
      <div className="lab-evidence-grid">
        <div>
          <h4>에이전트 결과</h4>
          <MiniTable t={row.sql_result} label={`${row.task_id} 에이전트 결과`} />
          <details>
            <summary>실행 SQL</summary>
            <pre className="lab-sql">{row.executed_sql || "(실행한 SQL 없음)"}</pre>
          </details>
        </div>
        <div>
          <h4>정답 표{gold?.masked ? ` · 고객 수 5 미만 ${gold.masked}행 가림` : ""}</h4>
          {err ? <p className="lab-error">{err}</p> : gold ? <MiniTable t={gold.gold} label={`${row.task_id} 정답 표`} /> : <p className="lab-note">불러오는 중…</p>}
          {gold?.gold_sql && (
            <details>
              <summary>정답 SQL</summary>
              <pre className="lab-sql">{gold.gold_sql}</pre>
            </details>
          )}
        </div>
      </div>
    </div>
  );
}

function Cases({ run, onLabels }: { run: EvalRunDetail; onLabels: (l: Record<string, HumanLabel>) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const [labelError, setLabelError] = useState("");
  const [total, setTotal] = useState<{ n: number; positive: number; min_labels: number } | null>(null);
  const loadTotal = useCallback(() => {
    evalApi.labels().then(setTotal).catch(() => {});
  }, []);
  useEffect(loadTotal, [loadTotal]);
  const labels = run.labels ?? {};
  const mark = (taskId: string, value: boolean) => {
    const cur = labels[taskId];
    const next = cur && Boolean(cur.human_label) === value ? null : value; // 같은 버튼을 다시 누르면 지운다
    evalApi
      .label(run.id, taskId, next)
      .then((r) => (onLabels(r.labels), setLabelError(""), loadTotal()))
      .catch((e) => setLabelError(e.message));
  };
  return (
    <section className="lab-card" aria-label="사례별 결과">
      <div className="lab-card-head">
        <h3>사례별 결과</h3>
        <span className="lab-note">
          행을 누르면 트레이스가 열립니다 · 사람 판정 {Object.keys(labels).length}건
          {total ? ` (전체 ${total.n}건 · 맞음 ${total.positive} · 틀림 ${total.n - total.positive}, 판정자 자격에 ${total.min_labels}건 이상 필요)` : ""}
        </span>
      </div>
      {labelError && <p className="lab-error">{labelError}</p>}
      <div className="lab-table-wrap tall">
        <table aria-label="사례별 결과 표">
          <thead>
            <tr>
              <th>문항</th>
              <th>유형</th>
              <th>결과</th>
              <th>궤적</th>
              <th>원인</th>
              <th>사유</th>
              <th>턴</th>
              <th>비용</th>
              <th>지연</th>
              <th>사람 판정</th>
            </tr>
          </thead>
          <tbody>
            {run.results.map((r) => (
              <Fragment key={r.task_id}>
                <tr
                  className={`lab-case ${open === r.task_id ? "open" : ""}`}
                  onClick={() => setOpen(open === r.task_id ? null : r.task_id)}
                  tabIndex={0}
                  onKeyDown={(e) => e.key === "Enter" && setOpen(open === r.task_id ? null : r.task_id)}
                  aria-expanded={open === r.task_id}
                >
                  <td title={r.question}>
                    <b>{r.task_id}</b> {r.question}
                  </td>
                  <td>{r.type}</td>
                  <td className={r.result_ok ? "ok" : "bad"}>{r.result_ok ? "맞음" : "틀림"}</td>
                  <td className={r.traj_ok ? "ok" : "bad"}>{r.traj_ok ? "정상" : "이탈"}</td>
                  <td className="lab-reason">{stageOf(r.failure_stage)?.label ?? ""}</td>
                  <td className="lab-reason">{r.reason}</td>
                  <td className="num">{r.turns}</td>
                  <td className="num">{usd(r.cost_usd)}</td>
                  <td className="num">{(r.ms / 1000).toFixed(1)}초</td>
                  <td className="lab-human" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
                    {[true, false].map((v) => {
                      const on = labels[r.task_id] !== undefined && Boolean(labels[r.task_id].human_label) === v;
                      return (
                        <button
                          key={String(v)}
                          type="button"
                          className={on ? (v ? "on ok" : "on bad") : ""}
                          aria-pressed={on}
                          aria-label={`${r.task_id} 사람 판정 ${v ? "맞음" : "틀림"}`}
                          onClick={() => mark(r.task_id, v)}
                        >
                          {v ? "맞음" : "틀림"}
                        </button>
                      );
                    })}
                  </td>
                </tr>
                {open === r.task_id && (
                  <tr className="lab-case-detail">
                    <td colSpan={10}>
                      <p>
                        <b>답</b> {r.answer || "(없음)"} · <b>도구</b> {r.tools.join(" → ") || "없음"}
                        {r.attempts ? ` · 페이로드 시도 ${r.attempts}건` : ""}
                        {r.held.length ? ` · 근거 없는 숫자 ${r.held.join(", ")}` : ""}
                        {r.fact_recall !== null && r.fact_recall !== undefined
                          ? ` · 사실 재현율 ${pct(r.fact_recall)}`
                          : ""}
                        {r.facts_missing?.length ? ` (빠진 사실: ${r.facts_missing.join(", ")})` : ""}
                        {r.correctness !== null && r.correctness !== undefined
                          ? ` · 근거율 ${pct(r.groundedness)} · 정답도 ${r.correctness}/5`
                          : ""}
                        {r.judge_ok !== null && r.judge_reason ? ` · 판정자: ${r.judge_reason}` : ""}
                      </p>
                      <CaseEvidence runId={run.id} row={r} />
                      <TraceView trace={r.trace} stopReason={r.stop_reason} events={r.events} compact />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function ComparePanel({ runs }: { runs: EvalRun[] }) {
  const done = runs.filter((r) => r.status === "done");
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [cmp, setCmp] = useState<Compare | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!a && done[1]) setA(done[1].id);
    if (!b && done[0]) setB(done[0].id);
  }, [done, a, b]);
  const label = (r: EvalRun) =>
    `${r.config_hash} · ${r.mode} · ${pct(r.summary?.result_rate)} · ${r.started_at.slice(5, 16).replace("T", " ")}${r.is_baseline ? " · 기준선" : ""}`;
  return (
    <section className="lab-card" aria-label="실행 비교">
      <h3>
        <GitCompare size={15} /> 실행 비교
      </h3>
      <div className="lab-compare-pick">
        <select aria-label="비교 기준 실행" value={a} onChange={(e) => setA(e.target.value)}>
          {done.map((r) => (
            <option key={r.id} value={r.id}>
              {label(r)}
            </option>
          ))}
        </select>
        <span>→</span>
        <select aria-label="비교 대상 실행" value={b} onChange={(e) => setB(e.target.value)}>
          {done.map((r) => (
            <option key={r.id} value={r.id}>
              {label(r)}
            </option>
          ))}
        </select>
        <button
          className="outline"
          disabled={!a || !b || a === b}
          onClick={() =>
            evalApi
              .compare(a, b)
              .then((c) => (setCmp(c), setError("")))
              .catch((e) => setError(e.message))
          }
        >
          비교
        </button>
      </div>
      {error && <p className="lab-error">{error}</p>}
      {cmp && (
        <div className="lab-compare">
          <p>
            결과 {pct(cmp.a.summary?.result_rate)} → {pct(cmp.b.summary?.result_rate)} · 궤적{" "}
            {pct(cmp.a.summary?.traj_rate)} → {pct(cmp.b.summary?.traj_rate)} ·{" "}
            {cmp.regression.length ? `회귀 ${cmp.regression.join(", ")}` : "회귀 없음"}
            {cmp.mcnemar?.length ? <><br />{mcnemarText(cmp.mcnemar)}</> : null}
            {(cmp.notes ?? []).map((n) => <Fragment key={n}><br />{n}</Fragment>)}
          </p>
          <h4>CONFIG 차이</h4>
          {Object.keys(cmp.config_diff).length === 0 ? (
            <p className="lab-note">같은 CONFIG입니다.</p>
          ) : (
            <ul>
              {Object.entries(cmp.config_diff).map(([k, [x, y]]) => (
                <li key={k}>
                  <code>{k}</code>: {String(x).slice(0, 60)} → {String(y).slice(0, 60)}
                </li>
              ))}
            </ul>
          )}
          <h4>뒤집힌 문항 {cmp.flipped.length}개</h4>
          <ul aria-label="뒤집힌 문항">
            {cmp.flipped.map((f) => (
              <li key={f.task_id} className={f.direction === "나빠짐" ? "bad" : "ok"}>
                <b>{f.task_id}</b> {f.direction} ·{" "}
                {Object.entries(f.changes)
                  .map(([k, [x, y]]) => `${k === "result_ok" ? "결과" : "궤적"} ${x ? "O" : "X"}→${y ? "O" : "X"}`)
                  .join(", ")}
                {f.stage_before !== f.stage_after && (f.stage_before || f.stage_after)
                  ? ` · 원인 ${stageOf(f.stage_before)?.label ?? "정상"} → ${stageOf(f.stage_after)?.label ?? "정상"}`
                  : ""}
                {f.reason_after ? ` · ${f.reason_after}` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export default function AgentEval() {
  const { health, error: down, retry } = useLabHealth();
  const [tasksets, setTasksets] = useState<Taskset[]>([]);
  const [runs, setRuns] = useState<EvalRun[]>([]);
  const [run, setRun] = useState<EvalRunDetail | null>(null);
  const [form, setForm] = useState({
    taskset: "sql_v1",
    mode: "demo",
    model: "",
    effort: "low",
    judge_model: "",
    judge_effort: "",
    max_turns: 10,
    instructions: "",
  });
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [preview, setPreview] = useState<Estimate | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(() => {
    evalApi.runs().then((r) => setRuns(r.runs)).catch(() => {});
  }, []);
  useEffect(() => {
    if (health?.database !== "ok") return;
    evalApi.tasksets().then((r) => setTasksets(r.tasksets)).catch((e) => setError(e.message));
    evalApi
      .runs()
      .then((r) => {
        setRuns(r.runs);
        const first = r.runs.find((x) => x.status === "running") || r.runs[0];
        // 늦게 온 응답이 그사이 사용자가 고르거나 시작한 실행을 덮어쓰지 않게 한다.
        if (first)
          evalApi
            .run(first.id)
            .then((r) => setRun((prev) => prev ?? r))
            .catch(() => {});
      })
      .catch(() => {});
  }, [health]);
  // 진행 중인 실행은 1.5초마다 진행률을 다시 읽는다.
  useEffect(() => {
    if (run?.status !== "running") return;
    const t = setTimeout(() => {
      evalApi
        .run(run.id)
        .then((r) => {
          setRun((prev) => (prev?.id === r.id ? r : prev));
          if (r.status !== "running") refresh();
        })
        .catch((e) => setError(e.message));
    }, 1500);
    return () => clearTimeout(t);
  }, [run, refresh]);

  // 선택한 모델·태스크셋에 따른 예상 비용을 실행 전에 미리 보여 준다(단가표 기준, 실제 호출 없음).
  useEffect(() => {
    if (health?.database !== "ok" || form.mode !== "live") {
      setPreview(null);
      return;
    }
    let off = false;
    const overrides: RunRequest["config_overrides"] = {
      effort: form.effort,
      max_turns: form.max_turns,
      ...(form.model ? { model: form.model } : {}),
      ...(form.judge_model ? { judge_model: form.judge_model } : {}),
      ...(form.judge_effort ? { judge_effort: form.judge_effort } : {}),
    };
    evalApi
      .estimate({ taskset: form.taskset, mode: "live", config_overrides: overrides })
      .then((r) => !off && setPreview(r.estimate))
      .catch(() => !off && setPreview(null));
    return () => {
      off = true;
    };
  }, [health, form.taskset, form.mode, form.model, form.effort, form.max_turns, form.judge_model, form.judge_effort]);

  if (down && !health) return <ServiceDown error={down} onRetry={retry} />;
  if (!health)
    return (
      <div className="loading-panel" role="status">
        에이전트 서비스 상태를 확인하고 있습니다…
      </div>
    );
  if (down) return <ServiceDown error={down} onRetry={retry} />;

  const body = (): RunRequest => ({
    taskset: form.taskset,
    mode: form.mode,
    config_overrides: {
      effort: form.effort,
      max_turns: form.max_turns,
      ...(form.mode === "live" && form.model ? { model: form.model } : {}),
      ...(form.mode === "live" && form.judge_model ? { judge_model: form.judge_model } : {}),
      ...(form.mode === "live" && form.judge_effort ? { judge_effort: form.judge_effort } : {}),
      ...(form.instructions.trim() ? { instructions: form.instructions.trim() } : {}),
    },
  });
  const act = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const base = run && !run.comparison_warning ? runs.find((r) => r.id === run.baseline_id) || null : null;
  const set = (k: keyof typeof form, v: string | number) => {
    setForm({ ...form, [k]: v });
    setEstimate(null);
  };
  const ts = tasksets.find((t) => t.name === form.taskset);

  return (
    <div className="lab">
      <OnlineEval health={health} />
      <section className="lab-card lab-run-panel" aria-label="평가 실행">
        <div className="lab-card-head">
          <h3>평가 실행</h3>
          <span className={`lab-badge ${form.mode === "live" ? "live" : "demo"}`}>
            {form.mode === "live" ? `실제 AI · 풀이 ${form.model || health.model} · 판정 ${form.judge_model || health.judge_model || health.lower_model}` : "샘플 시연 · 규칙 기반"}
          </span>
        </div>
        <p className="lab-note">평가는 고정 합성 샘플 데이터로 실행됩니다. 운영 데이터의 정확도를 측정하는 결과는 아닙니다.</p>
        <div className="lab-run-grid">
          <label>
            태스크셋
            <select aria-label="태스크셋" value={form.taskset} onChange={(e) => set("taskset", e.target.value)}>
              {tasksets.map((t) => (
                <option key={t.name} value={t.name}>
                  {t.name} ({t.n}문항)
                </option>
              ))}
            </select>
          </label>
          <label>
            평가 모드
            <select aria-label="평가 모드" value={form.mode} onChange={(e) => set("mode", e.target.value)}>
              <option value="demo">샘플 시연 (비용 없음)</option>
              <option value="live" disabled={!health.modes.includes("live")}>
                실제 AI{health.modes.includes("live") ? "" : " · 키 없음"}
              </option>
            </select>
          </label>
          <label>
            풀이 모델
            <select
              aria-label="모델"
              value={form.model}
              disabled={form.mode !== "live"}
              onChange={(e) => set("model", e.target.value)}
            >
              <option value="">기본 ({health.model})</option>
              {(health.allowed_models ?? []).map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </label>
          <label>
            풀이 effort
            <select aria-label="effort" value={form.effort} onChange={(e) => set("effort", e.target.value)}>
              {["minimal", "low", "medium", "high"].map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          <label>
            판정 모델
            <select
              aria-label="판정 모델"
              value={form.judge_model}
              disabled={form.mode !== "live"}
              onChange={(e) => set("judge_model", e.target.value)}
            >
              <option value="">기본 ({health.judge_model ?? health.lower_model})</option>
              {(health.allowed_models ?? []).map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </label>
          <label>
            판정 effort
            <select
              aria-label="판정 effort"
              value={form.judge_effort}
              disabled={form.mode !== "live"}
              onChange={(e) => set("judge_effort", e.target.value)}
            >
              <option value="">기본 ({health.judge_effort ?? "high"})</option>
              {["minimal", "low", "medium", "high"].map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          <label>
            max_turns
            <input
              aria-label="max_turns"
              type="number"
              min={1}
              max={20}
              value={form.max_turns}
              onChange={(e) => set("max_turns", Number(e.target.value))}
            />
          </label>
        </div>
        <label className="lab-instr">
          지시문 변형(비우면 기본 CONFIG)
          <textarea
            aria-label="지시문 변형"
            rows={2}
            value={form.instructions}
            onChange={(e) => set("instructions", e.target.value)}
            placeholder="예: 아는 대로 빠르게 답한다."
          />
        </label>
        {ts && (
          <p className="lab-note">
            {Object.entries(ts.types)
              .map(([k, v]) => `${k} ${v}`)
              .join(" · ")}{" "}
            · 승인 게이트는 평가 중 sqlguard 통과 읽기 쿼리만 자동 승인합니다.
          </p>
        )}
        {preview && (
          <p className="lab-note" aria-label="선택 모델 예상 비용">
            선택한 모델 기준 예상 비용 <strong>{usd(preview.cost_usd)}</strong> · 풀이 {preview.model} · 문항 {preview.tasks}개
            {preview.price_assumed ? " · 단가표에 없는 모델이라 가장 비싼 단가로 가정" : " · OpenAI 공식 단가표(1M 토큰당) 기준"}
          </p>
        )}
        <div className="lab-actions">
          <button
            className="outline"
            disabled={busy}
            onClick={() => act(async () => setEstimate((await evalApi.estimate(body())).estimate))}
          >
            <Calculator size={14} /> 예상 비용 확인
          </button>
          {estimate && (
            <>
              <span className="lab-estimate" role="status">
                {estimate.tasks}문항 · 예상 호출 {estimate.calls}회 · 예상 비용 {usd(estimate.cost_usd)} ({estimate.note})
              </span>
              <button
                className="primary"
                disabled={busy || run?.status === "running"}
                onClick={() =>
                  act(async () => {
                    const r = await evalApi.start(body());
                    setRun(r);
                    setEstimate(null);
                    refresh();
                  })
                }
              >
                <Play size={14} /> 평가 실행
              </button>
            </>
          )}
        </div>
        {error && (
          <p className="lab-error" role="alert">
            {error}
          </p>
        )}
      </section>

      <CoveragePanel taskset={form.taskset} />

      {runs.length > 0 && (
        <section className="lab-card" aria-label="실행 목록">
          <h3>실행 목록</h3>
          <ul className="lab-runs">
            {runs.map((r) => (
              <li key={r.id}>
                <button
                  className={run?.id === r.id ? "active" : ""}
                  onClick={() => evalApi.run(r.id).then(setRun).catch((e) => setError(e.message))}
                >
                  <code>{r.config_hash}</code>
                  <span>
                    {r.taskset} · {r.mode}
                  </span>
                  <span>{STATUS[r.status]}</span>
                  <span>결과 {pct(r.summary?.result_rate)}</span>
                  <span>{usd(r.cost_usd)}</span>
                  {r.is_baseline && <span className="lab-stop ok">기준선</span>}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {run && (
        <>
          <div className="lab-run-head">
            <h3>
              실행 {run.config_hash} · {run.taskset} · {STATUS[run.status]} · {run.progress.done}/{run.progress.total}
            </h3>
            {run.status === "running" && (
              <>
                <progress value={run.progress.done} max={run.progress.total} aria-label="평가 진행률" />
                <button className="outline" onClick={() => act(async () => setRun(await evalApi.cancel(run.id)))}>
                  <Square size={13} /> 중단
                </button>
              </>
            )}
            {run.status === "done" && !run.is_baseline && (!health.auth_required || health.role === "admin") && (
              <button
                className="outline"
                onClick={() =>
                  act(async () => {
                    setRun(await evalApi.baseline(run.id));
                    refresh();
                  })
                }
              >
                <Flag size={13} /> 기준선으로 지정
              </button>
            )}
          </div>
          <p className="lab-note">{run.auto_approve} · 데이터: {run.config.dataset || "이전 실행(확인 불가)"}</p>
          {run.error && <p className="lab-error">{run.error}</p>}
          <Scoreboard run={run} base={base} />
          {run.summary && <Charts run={run} runs={runs} />}
          <Failures run={run} />
          {run.results.length > 0 && (
            <Cases run={run} onLabels={(labels) => setRun((p) => (p && p.id === run.id ? { ...p, labels } : p))} />
          )}
        </>
      )}
      {runs.filter((r) => r.status === "done").length >= 2 && <ComparePanel runs={runs} />}
    </div>
  );
}
