-- AI 에이전트 랩 (PLAN §4.5, D4)
-- 1) 조회용 lab 스키마: PII를 뺀 정의자 권한 뷰. 기존 테이블은 RLS(정책 없음)라
--    security_invoker 뷰는 lab_reader에게 0행이 되므로 기본(정의자) 뷰를 쓴다.
--    lab 스키마는 PostgREST에 노출하지 않는다.
-- 2) 운영 테이블 public.lab_*: RLS on, 정책 없음(기존 규칙과 동일).

CREATE SCHEMA IF NOT EXISTS lab;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lab_reader') THEN
    CREATE ROLE lab_reader NOLOGIN NOINHERIT;
  END IF;
END $$;
-- SET LOCAL ROLE lab_reader 가 가능하도록 앱 사용자에게 멤버십을 준다.
GRANT lab_reader TO CURRENT_USER;

CREATE OR REPLACE VIEW lab.v_customers AS
  SELECT id, grade, joined_at, home_store_id FROM public.customers;           -- name(PII) 제외
CREATE OR REPLACE VIEW lab.v_stores AS SELECT id, name FROM public.stores;
CREATE OR REPLACE VIEW lab.v_products AS SELECT id, name, category, price FROM public.products;
CREATE OR REPLACE VIEW lab.v_orders AS
  SELECT id, customer_id, store_id, channel, ordered_at, status, campaign_target_id FROM public.orders;
CREATE OR REPLACE VIEW lab.v_order_items AS
  SELECT id, order_id, product_id, quantity, unit_price FROM public.order_items;
CREATE OR REPLACE VIEW lab.v_payments AS
  SELECT id, order_id, amount, method, paid_at FROM public.payments;
CREATE OR REPLACE VIEW lab.v_campaigns AS
  SELECT id, name, channel, start_date, end_date FROM public.campaigns;
CREATE OR REPLACE VIEW lab.v_campaign_targets AS
  SELECT id, campaign_id, customer_id, store_id, channel, targeted_at FROM public.campaign_targets;
CREATE OR REPLACE VIEW lab.v_campaign_spend AS
  SELECT campaign_id, store_id, channel, date, planned, spent FROM public.campaign_spend;
CREATE OR REPLACE VIEW lab.v_app_sessions AS
  SELECT id, customer_id, store_id, channel, session_date, duration_seconds, viewed_product, added_cart, order_id
  FROM public.app_sessions;
CREATE OR REPLACE VIEW lab.v_budget_daily AS
  SELECT date, store_id, channel, department, planned, spent, sales_target FROM public.budget_daily;

REVOKE ALL ON SCHEMA lab FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA lab FROM PUBLIC;
GRANT USAGE ON SCHEMA lab TO lab_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA lab TO lab_reader;

DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON SCHEMA lab FROM %I', r);
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA lab FROM %I', r);
    END IF;
  END LOOP;
END $$;

CREATE TABLE IF NOT EXISTS lab_sessions (
  id uuid PRIMARY KEY,
  kind text NOT NULL DEFAULT 'sql' CHECK (kind IN ('sql', 'eval')),
  mode text NOT NULL DEFAULT 'demo' CHECK (mode IN ('demo', 'live')),
  question text NOT NULL,
  status text NOT NULL,
  stop_reason text,
  answer text,
  messages jsonb NOT NULL DEFAULT '[]',
  pending jsonb NOT NULL DEFAULT '[]',
  stats jsonb NOT NULL DEFAULT '{}',
  version int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_lab_sessions_updated ON lab_sessions (kind, updated_at DESC);

CREATE TABLE IF NOT EXISTS lab_trace (
  id bigserial PRIMARY KEY,
  session_id uuid NOT NULL REFERENCES lab_sessions(id) ON DELETE CASCADE,
  turn int NOT NULL,
  tools jsonb NOT NULL DEFAULT '[]',
  input_tokens int NOT NULL DEFAULT 0,
  output_tokens int NOT NULL DEFAULT 0,
  cost_usd double precision NOT NULL DEFAULT 0,
  ms int NOT NULL DEFAULT 0,
  stop_reason text,
  events jsonb NOT NULL DEFAULT '[]',
  at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_lab_trace_session ON lab_trace (session_id, turn);

CREATE TABLE IF NOT EXISTS lab_audit (
  id bigserial PRIMARY KEY,
  session_id uuid REFERENCES lab_sessions(id) ON DELETE CASCADE,
  sql text NOT NULL,
  approved boolean NOT NULL DEFAULT false,
  edited boolean NOT NULL DEFAULT false,
  row_count int,
  ms int,
  error text,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS lab_results (
  id uuid PRIMARY KEY,
  session_id uuid REFERENCES lab_sessions(id) ON DELETE CASCADE,
  sql text NOT NULL,
  columns jsonb NOT NULL,
  rows jsonb NOT NULL,
  truncated boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS lab_saved_queries (
  id uuid PRIMARY KEY,
  title text NOT NULL,
  question text NOT NULL,
  sql text NOT NULL,
  verified boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS lab_eval_runs (
  id uuid PRIMARY KEY,
  taskset text NOT NULL,
  mode text NOT NULL DEFAULT 'demo',
  config jsonb NOT NULL DEFAULT '{}',
  config_hash text NOT NULL,
  status text NOT NULL,
  progress jsonb NOT NULL DEFAULT '{}',
  summary jsonb,
  is_baseline boolean NOT NULL DEFAULT false,
  cost_usd double precision NOT NULL DEFAULT 0,
  error text,
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);

CREATE TABLE IF NOT EXISTS lab_eval_results (
  id bigserial PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES lab_eval_runs(id) ON DELETE CASCADE,
  task_id text NOT NULL,
  type text,
  question text,
  answer text,
  result_ok boolean NOT NULL,
  traj_ok boolean NOT NULL,
  reason text,
  stop_reason text,
  turns int NOT NULL DEFAULT 0,
  tokens int NOT NULL DEFAULT 0,
  cost_usd double precision NOT NULL DEFAULT 0,
  ms int NOT NULL DEFAULT 0,
  trace jsonb NOT NULL DEFAULT '[]',
  events jsonb NOT NULL DEFAULT '[]',
  UNIQUE (run_id, task_id)
);

ALTER TABLE lab_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_trace ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_saved_queries ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_eval_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_eval_results ENABLE ROW LEVEL SECURITY;
