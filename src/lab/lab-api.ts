// AI 에이전트 랩 API 타입과 요청 함수. Node가 /api/lab/* 를 Python 서비스(:3002)로 프록시한다.
import { request } from "../api";

export type LabHealth = {
  status: string;
  database: "ok" | "error" | "unconfigured";
  model: string;
  lower_model: string;
  openai_key: boolean;
  modes: ("demo" | "live")[];
  cost_limit_usd: number;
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
    reason?: string;
    estimated_cost?: number;
    estimated_rows?: number;
  };
};
export type Cell = string | number | null;
export type LabResult = {
  id: string;
  sql: string;
  columns: string[];
  rows: Cell[][];
  truncated: boolean;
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
    };
export type SqlSession = {
  id: string;
  question: string;
  mode: "demo" | "live";
  status: "running" | "done" | "needs_approval" | "needs_input" | "stopped";
  stop_reason: string | null;
  answer: string | null;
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
  sessions: () =>
    request<{ sessions: SessionSummary[] }>("/api/lab/sql/sessions"),
  session: (id: string) => request<SqlSession>(`/api/lab/sql/sessions/${id}`),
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
