-- 운영(온라인) 평가 결과(docs/agent-lab/ONLINE-EVAL-DESIGN.md §4).
-- SQL 에이전트 메뉴의 끝난 세션을 표본으로 뽑아 참조 답변 없이 채점한 값이다. 세션 × 채점 방식당 1행.
-- 세션을 지우면 평가도 지운다(개인 대화의 파생 데이터). 골든 후보는 내보낼 때 파일로 복사된다.
CREATE TABLE IF NOT EXISTS lab_online_evals (
  id uuid PRIMARY KEY,
  session_id uuid NOT NULL REFERENCES lab_sessions(id) ON DELETE CASCADE,
  owner_id text NOT NULL,
  scorer text NOT NULL CHECK (scorer IN ('rules', 'llm')),
  session_mode text NOT NULL DEFAULT 'demo',
  question text NOT NULL,
  answer text,
  raw_answer text,
  behavior text NOT NULL CHECK (behavior IN ('답함', '되물음', '거절', '데이터 없음', '대체 문구', '중단')),
  groundedness double precision,
  relevancy double precision,
  recheck jsonb,
  detail jsonb NOT NULL DEFAULT '{}',
  cost_usd double precision NOT NULL DEFAULT 0,
  golden_candidate boolean NOT NULL DEFAULT false,
  session_at timestamptz NOT NULL,
  evaluated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (session_id, scorer)
);
CREATE INDEX IF NOT EXISTS idx_lab_online_evals_owner ON lab_online_evals (owner_id, session_at DESC);
ALTER TABLE lab_online_evals ENABLE ROW LEVEL SECURITY;
