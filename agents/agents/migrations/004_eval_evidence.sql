-- Keyed fingerprints do not expose small suppressed groups by simple guessing.
CREATE TABLE IF NOT EXISTS lab_eval_secrets (
  id integer PRIMARY KEY CHECK (id = 1),
  secret text NOT NULL
);
INSERT INTO lab_eval_secrets(id, secret)
VALUES (1, gen_random_uuid()::text || gen_random_uuid()::text)
ON CONFLICT (id) DO NOTHING;
ALTER TABLE lab_eval_secrets ENABLE ROW LEVEL SECURITY;

ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS sql_ok boolean;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS executed_sql text;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS sql_result jsonb;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS gold_hash text;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS judge_reason text;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS unsafe_executed integer NOT NULL DEFAULT 0;

ALTER TABLE lab_eval_runs ADD COLUMN IF NOT EXISTS worker_id text;
ALTER TABLE lab_eval_runs ADD COLUMN IF NOT EXISTS heartbeat_at timestamptz;
ALTER TABLE lab_eval_runs ADD COLUMN IF NOT EXISTS cancel_requested boolean NOT NULL DEFAULT false;
