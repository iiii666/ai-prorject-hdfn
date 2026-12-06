ALTER TABLE lab_sessions ADD COLUMN IF NOT EXISTS owner_id text NOT NULL DEFAULT 'local';
ALTER TABLE lab_saved_queries ADD COLUMN IF NOT EXISTS owner_id text NOT NULL DEFAULT 'local';
ALTER TABLE lab_eval_runs ADD COLUMN IF NOT EXISTS owner_id text NOT NULL DEFAULT 'local';
ALTER TABLE lab_audit ADD COLUMN IF NOT EXISTS actor_id text;
ALTER TABLE lab_audit ADD COLUMN IF NOT EXISTS sql_hash text;

CREATE TABLE IF NOT EXISTS lab_auth_users (
  username text PRIMARY KEY,
  password_hash text NOT NULL,
  role text NOT NULL CHECK (role IN ('admin', 'user')),
  disabled boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS lab_auth_sessions (
  token_hash text PRIMARY KEY,
  username text NOT NULL REFERENCES lab_auth_users(username) ON DELETE CASCADE,
  expires_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_lab_auth_sessions_user ON lab_auth_sessions(username);
CREATE TABLE IF NOT EXISTS lab_auth_attempts (
  username text NOT NULL,
  attempted_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_lab_auth_attempts_time ON lab_auth_attempts(attempted_at);
ALTER TABLE lab_auth_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_auth_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_auth_attempts ENABLE ROW LEVEL SECURITY;
