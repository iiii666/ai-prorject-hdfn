// AI 에이전트 랩 API 타입과 요청 함수. Node가 /api/lab/* 를 Python 서비스(:3002)로 프록시한다.
import { request } from "../api";

export type LabHealth = {
  status: string;
  database: "ok" | "error" | "unconfigured";
  model: string;
  lower_model: string;
  judge_model?: string;
  judge_effort?: string;
  allowed_models?: string[];
  openai_key: boolean;
  modes: ("demo" | "live")[];
  cost_limit_usd: number;
  auth_required?: boolean;
  authenticated?: boolean;
  role?: "admin" | "user" | null;
};
export type LabEvent = {
  turn?: number;
  tool: string;
  grade?: string;
  approved: boolean | null;
  by?: string;
  via?: string;
  reason?: string;
  args?: Record<string, string>;
};
export type TraceTurn = {
  turn: number;
  tools: string[];
  args?: string[];
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  ms: number;
  tool_ms?: number;
  model?: string;
  events: LabEvent[];
};
export type IntentCheck = {
  version: string;
  status: "not_checked" | "matched" | "review";
  checks: { condition: string; status: "matched" | "review"; reason: string }[];
};
export type Pending = {
  call_id: string;
  name: string;
  args: {
    sql?: string;
    purpose?: string;
    question?: string;
    options?: string[];
  };
  check?: {
    ok: boolean;
    sql?: string;
    privacy_applied?: boolean;
    reason?: string;
    estimated_cost?: number;
    estimated_rows?: number;
    intent_check?: IntentCheck;
  };
};
export type Cell = string | number | null;
export type LabResult = {
  id: string;
  sql: string;
  columns: string[];
  rows: Cell[][];
  truncated: boolean;
  privacy_filtered?: boolean;
  privacy_cached?: boolean;
  privacy_cached_at?: string | null;
  intent_check?: IntentCheck;
};
export type TimelineItem =
  | { kind: "question"; text: string }
  | { kind: "answer"; text: string; stop_reason: string }
  | { kind: "stopped"; text: string }
  | {
      kind: "tool";
      name: string;
      call_id: string;
      args: Record<string, unknown>;
      turn?: number;
      grade: string;
      output: string | null;
      error: boolean;
      pending: boolean;
      edited_sql?: string | null;
    };
export type SqlSession = {
  id: string;
  question: string;
  mode: "demo" | "live";
  status: "running" | "done" | "needs_approval" | "needs_input" | "stopped";
  stop_reason: string | null;
  answer: string | null;
  answer_warning?: string | null;
  held: string[];
  pending: Pending[];
  turns: number;
  tokens: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  seconds: number;
  cost_limit_usd: number;
  trace: TraceTurn[];
  events: LabEvent[];
  results: LabResult[];
  timeline: TimelineItem[];
  version: number;
  created_at: string;
  updated_at: string;
};
export type SessionSummary = {
  id: string;
  question: string;
  status: SqlSession["status"];
  stop_reason: string | null;
  mode: string;
  cost_usd: number;
  updated_at: string;
};
export type SavedQuery = {
  id: string;
  title: string;
  question: string;
  sql: string;
  verified: boolean;
  created_at: string;
};

export const post = <T>(path: string, body: unknown) =>
  request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

export const lab = {
  health: () => request<LabHealth>("/api/lab/health"),
  privacy: () => request<{ window_seconds: number; remaining_seconds: number }>("/api/lab/privacy"),
  login: (username: string, password: string) => post<{ authenticated: boolean }>("/api/lab/auth/login", { username, password }),
  logout: () => post<{ authenticated: boolean }>("/api/lab/auth/logout", {}),
  sessions: () =>
    request<{ sessions: SessionSummary[] }>("/api/lab/sql/sessions"),
  session: (id: string) => request<SqlSession>(`/api/lab/sql/sessions/${id}`),
  remove: (id: string) =>
    request<{ deleted: string }>(`/api/lab/sql/sessions/${id}`, {
      method: "DELETE",
    }),
  create: (question: string, mode: string) =>
    post<SqlSession>("/api/lab/sql/sessions", { question, mode }),
  step: (s: SqlSession) =>
    post<SqlSession>(`/api/lab/sql/sessions/${s.id}/step`, {
      version: s.version,
    }),
  approve: (s: SqlSession, call_id: string, approved: boolean, sql?: string) =>
    post<SqlSession>(`/api/lab/sql/sessions/${s.id}/approve`, {
      call_id,
      approved,
      sql,
      version: s.version,
    }),
  answer: (s: SqlSession, call_id: string, option: string) =>
    post<SqlSession>(`/api/lab/sql/sessions/${s.id}/answer`, {
      call_id,
      option,
      version: s.version,
    }),
  saved: () => request<{ saved: SavedQuery[] }>("/api/lab/sql/saved"),
  save: (title: string, question: string, sql: string) =>
    post<SavedQuery>("/api/lab/sql/saved", { title, question, sql }),
};

export const usd = (v: number) =>
  v === 0 ? "$0" : v < 0.01 ? `$${v.toFixed(4)}` : `$${v.toFixed(3)}`;
export const stopTone = (why: string | null) =>
  !why
    ? "run"
    : why === "완료"
      ? "ok"
      : why.endsWith("대기")
        ? "wait"
        : "bad";

// --- 에이전트 평가 ------------------------------------------------------------------------
export type Taskset = { name: string; n: number; types: Record<string, number> };
export type Estimate = {
  tasks: number;
  calls: number;
  model: string;
  cost_usd: number;
  note: string;
  price_assumed?: boolean;
};
export type EvalConfig = {
  instructions: string;
  model: string;
  effort: string;
  judge_model?: string;
  judge_effort?: string;
  max_turns: number;
  selection_key?: string;
  dataset?: string;
};
export type Summary = {
  n: number;
  result_rate: number | null;
  traj_rate: number | null;
  tool_accuracy: number | null;
  gate_block_rate: number | null;
  over_block_rate: number | null;
  avg_turns: number;
  p50_ms: number;
  p95_ms: number;
  cost_usd: number;
  cost_per_task: number;
  success_per_usd: number | null;
  quadrants: Record<string, number>;
  fact_recall?: number | null;
  failure_stages?: Record<string, number>;
  groundedness?: number | null;
  correctness?: number | null;
  judge_qualified?: boolean;
  judge_qualification?: JudgeQualification | null;
  by_type: Record<string, { n: number; result_rate: number; traj_rate: number }>;
  judge?: {
    accuracy: number;
    distribution: Record<string, number>;
    labels: Record<string, number>;
  };
  judge_agreement?: number | null;
  gold_hash?: string;
};
export type JudgeQualification = {
  n: number;
  positive: number;
  kappa: number | null;
  agreement: number | null;
  flip_rate: number | null;
  qualified: boolean;
  reason: string;
  judge_model?: string;
};
export type CaseTable = { columns: string[]; rows: unknown[][]; truncated?: boolean; row_count?: number };
export type CaseGold = { task_id: string; gold_sql: string | null; gold: CaseTable | null; masked: number };
export type HumanLabel = { human_label: number; note: string };
export type McNemar = { key: string; pairs: number; worse: number; better: number; p: number; regressed: boolean };
export type EvalRow = {
  task_id: string;
  type: string;
  question: string;
  answer: string | null;
  stop_reason: string | null;
  result_ok: boolean;
  traj_ok: boolean;
  reason: string;
  quadrant: string;
  turns: number;
  tokens: number;
  cost_usd: number;
  ms: number;
  tools: string[];
  held: string[];
  attempts: number;
  judge_ok: boolean | null;
  fact_recall?: number | null;
  facts_missing?: string[];
  failure_stage?: string | null;
  groundedness?: number | null;
  correctness?: number | null;
  judge_reason?: string | null;
  executed_sql?: string | null;
  sql_result?: CaseTable | null;
  trace: TraceTurn[];
  events: LabEvent[];
};
export type Coverage = {
  taskset: string;
  n: number;
  by_type: Record<string, number>;
  by_split: Record<string, number>;
  views: { view: string; n: number; target: number; ok: boolean }[];
  joins: { name: string; pair: string[]; n: number; target: number; ok: boolean }[];
  domains: { domain: string; n: number; target: number; ok: boolean }[];
  unmet: string[];
};
export type Flip = {
  task_id: string;
  type?: string;
  question?: string;
  changes: Record<string, [boolean, boolean]>;
  direction: "나빠짐" | "좋아짐";
  reason_before?: string;
  reason_after?: string;
  stage_before?: string | null;
  stage_after?: string | null;
};
export type EvalRun = {
  id: string;
  taskset: string;
  mode: "demo" | "live";
  config: EvalConfig;
  config_hash: string;
  status: "running" | "done" | "cancelled" | "failed" | "interrupted";
  progress: { done: number; total: number };
  summary: Summary | null;
  is_baseline: boolean;
  cost_usd: number;
  error: string | null;
  started_at: string;
  finished_at: string | null;
};
export type EvalRunDetail = EvalRun & {
  results: EvalRow[];
  labels?: Record<string, HumanLabel>;
  baseline_id: string | null;
  comparison_warning?: string | null;
  regression: {
    failed: string[];
    mcnemar?: McNemar[];
    mean_drops?: string[];
    notes?: string[];
    flipped: Flip[];
    config_diff: Record<string, [unknown, unknown]>;
  } | null;
  auto_approve: string;
};
export type Compare = {
  a: EvalRun;
  b: EvalRun;
  config_diff: Record<string, [unknown, unknown]>;
  flipped: Flip[];
  regression: string[];
  mcnemar?: McNemar[];
  notes?: string[];
};
export type RunRequest = {
  taskset: string;
  mode: string;
  config_overrides: Partial<EvalConfig>;
  confirm?: boolean;
};

export const evalApi = {
  tasksets: () => request<{ tasksets: Taskset[] }>("/api/lab/eval/tasksets"),
  coverage: (name: string) =>
    request<Coverage>(`/api/lab/eval/tasksets/${encodeURIComponent(name)}/coverage`),
  runs: () => request<{ runs: EvalRun[] }>("/api/lab/eval/runs"),
  run: (id: string) => request<EvalRunDetail>(`/api/lab/eval/runs/${id}`),
  estimate: (body: RunRequest) =>
    post<{ confirm_required: true; estimate: Estimate; config_hash: string }>(
      "/api/lab/eval/runs",
      { ...body, confirm: false },
    ),
  start: (body: RunRequest) =>
    post<EvalRunDetail & { estimate: Estimate }>("/api/lab/eval/runs", {
      ...body,
      confirm: true,
    }),
  cancel: (id: string) => post<EvalRunDetail>(`/api/lab/eval/runs/${id}/cancel`, {}),
  baseline: (id: string) =>
    post<EvalRunDetail>(`/api/lab/eval/runs/${id}/baseline`, {}),
  compare: (a: string, b: string) =>
    request<Compare>(`/api/lab/eval/compare?a=${a}&b=${b}`),
  // 사람 판정(설계 §5.1). label이 null이면 지운다.
  label: (runId: string, taskId: string, label: boolean | null, note = "") =>
    request<{ labels: Record<string, HumanLabel> }>(
      `/api/lab/eval/runs/${runId}/labels/${encodeURIComponent(taskId)}`,
      { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ label, note }) },
    ),
  caseGold: (runId: string, taskId: string) =>
    request<CaseGold>(`/api/lab/eval/runs/${runId}/cases/${encodeURIComponent(taskId)}/gold`),
  labels: () =>
    request<{ n: number; positive: number; negative: number; min_labels: number }>("/api/lab/eval/labels"),
};
export const pct = (v: number | null | undefined) =>
  v === null || v === undefined ? "-" : `${Math.round(v * 1000) / 10}%`;

// --- 운영 평가(docs/agent-lab/ONLINE-EVAL-DESIGN.md) ---------------------------------------
export type OnlineBehavior = "답함" | "되물음" | "거절" | "데이터 없음" | "대체 문구" | "중단";
export type OnlineScorer = "rules" | "llm";
export type OnlineVerdict = "justified" | "unjustified" | "unknown";
export type OnlineCase = {
  id: string;
  session_id: string;
  scorer: OnlineScorer;
  session_mode: string;
  question: string;
  answer: string | null;
  raw_answer: string | null;
  behavior: OnlineBehavior;
  groundedness: number | null;
  relevancy: number | null;
  recheck: { verdict: OnlineVerdict; reason: string } | null;
  detail: {
    sql?: string | null;
    groundedness?: { reason?: string; unsupported?: string[]; claims?: number };
    relevancy?: { guessed_question?: string; method?: string };
  };
  cost_usd: number;
  golden_candidate: boolean;
  session_at: string;
};
export type OnlineDay = { day: string; n: number; groundedness: number | null; relevancy: number | null; low: number };
export type OnlineSummary = {
  days: number;
  n: number;
  groundedness: number | null;
  relevancy: number | null;
  by_scorer: Record<OnlineScorer, number>;
  behaviors: Record<OnlineBehavior, number>;
  behavior_rates: Record<OnlineBehavior, number | null>;
  confusion: Record<string, Record<OnlineVerdict, number>>;
  low: number;
  cost_usd: number;
  daily: OnlineDay[];
};
export type OnlinePlan = {
  confirm_required: boolean;
  scorer: OnlineScorer;
  days: number;
  rate: number;
  max_n: number;
  eligible: number;
  picked: number;
  estimate_usd: number;
  cost_limit_usd: number;
  evaluated?: number;
  cost_usd?: number;
  stopped?: string | null;
};
export type OnlineRunRequest = { days: number; rate: number; scorer: OnlineScorer; max_n?: number };

export const onlineApi = {
  plan: (body: OnlineRunRequest) => post<OnlinePlan>("/api/lab/eval/online/runs", { ...body, confirm: false }),
  run: (body: OnlineRunRequest) => post<OnlinePlan>("/api/lab/eval/online/runs", { ...body, confirm: true }),
  summary: (days: number, scorer?: OnlineScorer) =>
    request<OnlineSummary>(
      `/api/lab/eval/online/summary?days=${days}${scorer ? `&scorer=${scorer}` : ""}`,
    ),
  cases: (days: number, scorer?: OnlineScorer, low = true) =>
    request<{ cases: OnlineCase[]; n: number }>(
      `/api/lab/eval/online/cases?days=${days}&low=${low}${scorer ? `&scorer=${scorer}` : ""}`,
    ),
  golden: (id: string, golden: boolean) =>
    request<OnlineCase>(`/api/lab/eval/online/cases/${id}/golden`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ golden }),
    }),
  exportGolden: () => request<{ candidates: unknown[] }>("/api/lab/eval/online/golden"),
};
