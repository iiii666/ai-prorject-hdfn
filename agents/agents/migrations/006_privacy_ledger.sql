CREATE TABLE IF NOT EXISTS lab_privacy_queries (
  id uuid PRIMARY KEY,
  fingerprint text NOT NULL,
  metric_families text[] NOT NULL,
  owner_id text NOT NULL,
  state text NOT NULL CHECK (state IN ('pending', 'complete', 'failed')),
  result jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lab_privacy_queries_expires ON lab_privacy_queries(expires_at);
CREATE INDEX IF NOT EXISTS idx_lab_privacy_queries_families ON lab_privacy_queries USING gin(metric_families);
ALTER TABLE lab_privacy_queries ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_results ADD COLUMN IF NOT EXISTS metadata jsonb NOT NULL DEFAULT '{}';
