-- G3: 사실 재현율과 실패 원인(docs/agent-lab/GOLDEN-DATASET-DESIGN.md §4.2·§4.3)
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS fact_recall double precision;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS facts_missing jsonb NOT NULL DEFAULT '[]';
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS failure_stage text;
