-- 평가 결과의 사분면·도구 순서·출력 게이트·인젝션 시도·판정자 판정 (Phase 7)
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS quadrant text;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS tools jsonb NOT NULL DEFAULT '[]';
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS held jsonb NOT NULL DEFAULT '[]';
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS attempts int NOT NULL DEFAULT 0;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS judge_ok boolean;
CREATE INDEX IF NOT EXISTS idx_lab_eval_runs_started ON lab_eval_runs (started_at DESC);
