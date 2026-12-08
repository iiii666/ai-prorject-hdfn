-- G5: 답변 판정자 점수(docs/agent-lab/GOLDEN-DATASET-DESIGN.md §4.2 ②·③)
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS groundedness double precision;
ALTER TABLE lab_eval_results ADD COLUMN IF NOT EXISTS correctness integer;

-- 사람 판정 라벨(§5.1). 사례 행의 "사람 판정" 버튼이 쓴다. 판정자 자격(kappa) 계산의 정답이다.
CREATE TABLE IF NOT EXISTS lab_eval_labels (
  run_id uuid NOT NULL REFERENCES lab_eval_runs(id) ON DELETE CASCADE,
  task_id text NOT NULL,
  owner_id text NOT NULL,
  human_label boolean NOT NULL,
  note text NOT NULL DEFAULT '',
  labeled_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, task_id)
);
ALTER TABLE lab_eval_labels ENABLE ROW LEVEL SECURITY;
