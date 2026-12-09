// 운영 평가 패널: SQL 에이전트 메뉴의 실제 대화를 표본으로 뽑아 근거율·관련성·행동을 본다
// (docs/agent-lab/ONLINE-EVAL-DESIGN.md). 규칙 채점은 비용이 없고, AI 채점은 예상 비용을 확인한 뒤 실행한다.
import { Fragment, useCallback, useEffect, useState } from "react";
import { Calculator, Download, Play, Star } from "lucide-react";
import {
  onlineApi,
  pct,
  usd,
  type LabHealth,
  type OnlineBehavior,
  type OnlineCase,
  type OnlinePlan,
  type OnlineScorer,
  type OnlineSummary,
} from "./lab-api";

const BEHAVIORS: OnlineBehavior[] = ["답함", "되물음", "거절", "데이터 없음", "대체 문구", "중단"];
const SILENT: OnlineBehavior[] = ["거절", "데이터 없음", "대체 문구"];
const VERDICT: Record<string, string> = { justified: "타당", unjustified: "부당", unknown: "판단 불가" };
const SCORER: Record<OnlineScorer, string> = { rules: "규칙 채점 (비용 없음)", llm: "AI 채점" };
const num = (v: number | null | undefined) => (v === null || v === undefined ? "-" : v.toFixed(2));

function Cases({ cases, onToggle }: { cases: OnlineCase[]; onToggle: (c: OnlineCase) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!cases.length) return <p className="lab-note">기준 아래 사례가 없습니다.</p>;
  return (
    <div className="lab-table-wrap">
      <table aria-label="낮은 점수 사례">
        <thead>
          <tr>
            <th>시각</th>
            <th>질문</th>
            <th>행동</th>
            <th>근거율</th>
            <th>관련성</th>
            <th>2차 확인</th>
            <th>채점</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {cases.map((c) => (
            <Fragment key={c.id}>
              <tr className="lab-online-row" onClick={() => setOpen(open === c.id ? null : c.id)}>
                <td>{c.session_at.slice(5, 16).replace("T", " ")}</td>
                <td>{c.question}</td>
                <td>{c.behavior}</td>
                <td>{num(c.groundedness)}</td>
                <td>{num(c.relevancy)}</td>
                <td>{c.recheck ? VERDICT[c.recheck.verdict] : "-"}</td>
                <td>{c.scorer === "llm" ? "AI" : "규칙"}</td>
                <td>
                  <button
                    className={c.golden_candidate ? "primary" : "outline"}
                    aria-pressed={c.golden_candidate}
                    onClick={(e) => {
                      e.stopPropagation();
                      onToggle(c);
                    }}
                  >
                    <Star size={12} /> {c.golden_candidate ? "골든 후보" : "골든 후보로"}
                  </button>
                </td>
              </tr>
              {open === c.id && (
                <tr>
                  <td colSpan={8}>
                    <dl className="lab-online-detail">
                      <dt>보인 답</dt>
                      <dd>{c.answer || "(없음)"}</dd>
                      {c.raw_answer && (
                        <>
                          <dt>원래 답(게이트 전)</dt>
                          <dd>{c.raw_answer}</dd>
                        </>
                      )}
                      {c.detail.groundedness?.reason && (
                        <>
                          <dt>근거 판정</dt>
                          <dd>
                            {c.detail.groundedness.reason}
                            {c.detail.groundedness.unsupported?.length
                              ? ` · 결과에 없는 숫자 ${c.detail.groundedness.unsupported.join(", ")}`
                              : ""}
                          </dd>
                        </>
                      )}
                      {c.detail.relevancy?.guessed_question && (
                        <>
                          <dt>복원 질문</dt>
                          <dd>{c.detail.relevancy.guessed_question}</dd>
                        </>
                      )}
                      {c.recheck && (
                        <>
                          <dt>2차 확인</dt>
                          <dd>
                            {VERDICT[c.recheck.verdict]} · {c.recheck.reason}
                          </dd>
                        </>
                      )}
                      {c.detail.sql && (
                        <>
                          <dt>실행 SQL</dt>
                          <dd>
                            <pre>{c.detail.sql}</pre>
                          </dd>
                        </>
                      )}
                    </dl>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function OnlineEval({ health }: { health: LabHealth }) {
  const [days, setDays] = useState(30);
  const [rate, setRate] = useState(1);
  const [scorer, setScorer] = useState<OnlineScorer>("rules");
  const [view, setView] = useState<OnlineScorer | "">("");
  const [summary, setSummary] = useState<OnlineSummary | null>(null);
  const [cases, setCases] = useState<OnlineCase[]>([]);
  const [plan, setPlan] = useState<OnlinePlan | null>(null);
  const [result, setResult] = useState<OnlinePlan | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    const s = view || undefined;
    Promise.all([onlineApi.summary(days, s), onlineApi.cases(days, s)])
      .then(([sum, cs]) => {
        setSummary(sum);
        setCases(cs.cases);
      })
      .catch((e) => setError(e.message));
  }, [days, view]);
  useEffect(load, [load]);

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
  const body = { days, rate, scorer };
  const run = () =>
    act(async () => {
      setResult(await onlineApi.run(body));
      setPlan(null);
      load();
    });
  const toggle = (c: OnlineCase) =>
    act(async () => {
      const r = await onlineApi.golden(c.id, !c.golden_candidate);
      setCases((prev) => prev.map((x) => (x.id === r.id ? r : x)));
    });
  const exportGolden = () =>
    act(async () => {
      const { candidates } = await onlineApi.exportGolden();
      const text = candidates.map((c) => JSON.stringify(c)).join("\n") + (candidates.length ? "\n" : "");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([text], { type: "application/jsonl" }));
      a.download = "online.jsonl";
      a.click();
      URL.revokeObjectURL(a.href);
    });
  const total = summary?.n || 0;

  return (
    <section className="lab-card" aria-label="운영 평가">
      <div className="lab-card-head">
        <h3>운영 평가 · SQL 에이전트 실제 질문</h3>
        <span className={`lab-badge ${scorer === "llm" ? "live" : "demo"}`}>{SCORER[scorer]}</span>
      </div>
      <p className="lab-note">
        SQL 에이전트 메뉴에서 끝난 대화를 표본으로 뽑아 참조 답변 없이 채점합니다. 근거율은 답의 주장이 실행 결과 표로
        확인되는 비율, 관련성은 답이 질문에 대한 것인지(동문서답)입니다. 정답 여부는 재지 않습니다. 거절·데이터 없음·대체
        문구는 틀려도 티가 나지 않아 한 번 더 확인합니다.
      </p>
      <div className="lab-run-grid">
        <label>
          기간
          <select aria-label="운영 평가 기간" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[7, 30, 90].map((d) => (
              <option key={d} value={d}>
                최근 {d}일
              </option>
            ))}
          </select>
        </label>
        <label>
          표본 비율
          <select
            aria-label="표본 비율"
            value={rate}
            onChange={(e) => {
              setRate(Number(e.target.value));
              setPlan(null);
            }}
          >
            {[1, 0.5, 0.2, 0.1].map((r) => (
              <option key={r} value={r}>
                {r * 100}%
              </option>
            ))}
          </select>
        </label>
        <label>
          채점 방식
          <select
            aria-label="채점 방식"
            value={scorer}
            onChange={(e) => {
              setScorer(e.target.value as OnlineScorer);
              setPlan(null);
            }}
          >
            <option value="rules">{SCORER.rules}</option>
            <option value="llm" disabled={!health.openai_key}>
              AI 채점{health.openai_key ? ` · ${health.lower_model}` : " · 키 없음"}
            </option>
          </select>
        </label>
        <label>
          보기
          <select aria-label="채점 결과 보기" value={view} onChange={(e) => setView(e.target.value as OnlineScorer | "")}>
            <option value="">전체</option>
            <option value="rules">규칙 채점만</option>
            <option value="llm">AI 채점만</option>
          </select>
        </label>
      </div>
      <div className="lab-actions">
        {scorer === "llm" ? (
          <button className="outline" disabled={busy} onClick={() => act(async () => setPlan(await onlineApi.plan(body)))}>
            <Calculator size={14} /> 예상 비용 확인
          </button>
        ) : (
          <button className="primary" disabled={busy} onClick={run}>
            <Play size={14} /> 표본 채점
          </button>
        )}
        {plan && (
          <>
            <span className="lab-estimate" role="status">
              대상 {plan.eligible}건 중 표본 {plan.picked}건(상한 {plan.max_n}) · 예상 비용 {usd(plan.estimate_usd)} · 상한{" "}
              {usd(plan.cost_limit_usd)}
            </span>
            <button className="primary" disabled={busy || !plan.picked} onClick={run}>
              <Play size={14} /> AI 채점 실행
            </button>
          </>
        )}
        <button className="outline" disabled={busy} onClick={exportGolden}>
          <Download size={14} /> 골든 후보 내보내기
        </button>
      </div>
      {result && (
        <p className="lab-note" role="status">
          대상 {result.eligible}건 · 표본 {result.picked}건 · 채점 {result.evaluated}건 · 비용 {usd(result.cost_usd || 0)}
          {result.stopped ? ` · ${result.stopped}` : ""}
        </p>
      )}
      {error && (
        <p className="lab-error" role="alert">
          {error}
        </p>
      )}

      {summary && (
        <>
          <div className="lab-online-metrics">
            <div>
              <span>평가 건수</span>
              <strong>{total}</strong>
            </div>
            <div>
              <span>근거율 평균</span>
              <strong>{num(summary.groundedness)}</strong>
            </div>
            <div>
              <span>관련성 평균</span>
              <strong>{num(summary.relevancy)}</strong>
            </div>
            <div>
              <span>낮은 점수</span>
              <strong>{summary.low}</strong>
            </div>
            <div>
              <span>채점 비용</span>
              <strong>{usd(summary.cost_usd)}</strong>
            </div>
          </div>
          {total === 0 ? (
            <p className="lab-note">
              이 기간에 채점한 대화가 없습니다. SQL 에이전트 메뉴에서 질문한 뒤 "표본 채점"을 누르세요.
            </p>
          ) : (
            <>
              <h4>행동 분포</h4>
              <ul className="lab-online-bars" aria-label="행동 분포">
                {BEHAVIORS.map((b) => (
                  <li key={b}>
                    <span>{b}</span>
                    <span className="lab-online-bar">
                      <i style={{ width: `${(summary.behavior_rates[b] ?? 0) * 100}%` }} />
                    </span>
                    <span>
                      {summary.behaviors[b]}건 · {pct(summary.behavior_rates[b])}
                    </span>
                  </li>
                ))}
              </ul>
              <h4>2차 확인 (틀려도 티 나지 않는 답)</h4>
              <div className="lab-table-wrap">
                <table aria-label="2차 확인 혼동 표">
                  <thead>
                    <tr>
                      <th>행동</th>
                      <th>타당</th>
                      <th>부당</th>
                      <th>판단 불가</th>
                    </tr>
                  </thead>
                  <tbody>
                    {SILENT.map((b) => (
                      <tr key={b}>
                        <td>{b}</td>
                        <td>{summary.confusion[b]?.justified ?? 0}</td>
                        <td className={summary.confusion[b]?.unjustified ? "lab-check bad" : ""}>
                          {summary.confusion[b]?.unjustified ?? 0}
                        </td>
                        <td>{summary.confusion[b]?.unknown ?? 0}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <h4>일별</h4>
              <div className="lab-table-wrap">
                <table aria-label="일별 운영 평가">
                  <thead>
                    <tr>
                      <th>날짜</th>
                      <th>건수</th>
                      <th>근거율</th>
                      <th>관련성</th>
                      <th>낮은 점수</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.daily.map((d) => (
                      <tr key={d.day}>
                        <td>{d.day}</td>
                        <td>{d.n}</td>
                        <td>{num(d.groundedness)}</td>
                        <td>{num(d.relevancy)}</td>
                        <td>{d.low}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <h4>낮은 점수 사례</h4>
              <p className="lab-note">
                근거율 1 미만, 관련성 기준 미만(AI 0.5 · 규칙 근사 0.05), 2차 확인 "부당"인 사례입니다. 규칙 채점의 관련성은
                글자 겹침 근사라 동문서답만 거릅니다.
              </p>
              <Cases cases={cases} onToggle={toggle} />
            </>
          )}
        </>
      )}
    </section>
  );
}
