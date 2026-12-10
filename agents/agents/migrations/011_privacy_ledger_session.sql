-- 같은 질문(세션) 안에서 에이전트가 SQL을 고쳐 다시 조회하는 것을 구분하기 위한 세션 표시.
ALTER TABLE lab_privacy_queries ADD COLUMN IF NOT EXISTS session_id text;
