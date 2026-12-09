-- G5d: 판정자 자격 결과 보존(docs/agent-lab/GOLDEN-DATASET-DESIGN.md §5.2).
-- 서버 메모리에만 두면 재시작마다 라벨 77건 × 3회를 다시 판정해 비용이 들고 kappa가 실행마다 조금씩 달라진다.
-- key는 판정자 모델·지시문·라벨·평가 샘플·채점 기준·자격 기준값의 해시다. 하나라도 바뀌면 새로 검사한다.
-- result는 집계값(kappa·반복 불일치·건수)만 담고 라벨 내용은 담지 않는다.
CREATE TABLE IF NOT EXISTS lab_eval_qualifications (
  key text PRIMARY KEY,
  result jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE lab_eval_qualifications ENABLE ROW LEVEL SECURITY;
