-- Persist the claim before SQL execution. A crash leaves an unknown outcome,
-- so the same approval must not execute again automatically.
CREATE TABLE IF NOT EXISTS lab_sql_claims (
  session_id uuid NOT NULL REFERENCES lab_sessions(id) ON DELETE CASCADE,
  call_id text NOT NULL,
  claimed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (session_id, call_id)
);
ALTER TABLE lab_sql_claims ENABLE ROW LEVEL SECURITY;
