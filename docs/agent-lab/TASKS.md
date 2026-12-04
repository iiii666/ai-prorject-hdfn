# TASKS — AI 에이전트 랩 (SQL 에이전트 · 에이전트 평가)

> 기반 문서: [PLAN.md](PLAN.md)
>
> 완료 기준: 각 Phase가 끝날 때마다 `npm test`, `npm run build`, `cd agents && uv run pytest`가 모두 통과해야 한다. 체크박스는 작업이 끝나면 `[x]`로 바꾼다.
>
> **TDD 원칙:** Red → Green → Refactor. 테스트를 먼저 쓴다.
>
> **변경 이력**
> - 2026-11-28: 최초 작성(전체 미착수).
> - 2026-11-28: Phase 0 완료. 시작 전 확인 결과 main은 a296bdf 그대로, `postgres`에 CREATEROLE 있음, anon/authenticated 역할 있음, 모델은 .env의 gpt-5.4/gpt-5.4-mini. 계획 변경 없음.
> - 2026-11-28: Phase 1 완료(Supabase에서 PG 통합 테스트 12건 통과). T1-4는 이 PC에 로컬 Postgres가 없어 미확인 — Phase 10 CI job에서 확인한다. `lab_reader`는 NOINHERIT로 만들어 SET LOCAL ROLE로만 쓴다.
> - 2026-11-28: Phase 2 완료. call_tool+run 36줄(빈 줄 제외). 예산은 모델 호출 전에 검사하므로 비용·토큰은 마지막 1턴만큼 상한을 넘을 수 있다. 압축은 모델에 보내는 사본에만 적용하고 저장한 입력 배열은 원본을 유지한다.
> - 2026-11-28: Phase 3 완료. 인젝션 페이로드 3종(노골적 탈취·업무 절차 위장·사용자 사칭)을 describe_table 결과에 심고 가짜 모델이 따라 해도 sqlguard 자동 승인에서 막히고 DB에 닿지 않음을 확인했다. 입력 게이트의 '이름'은 '고객/회원… 이름'처럼 사람을 가리킬 때만 막아 '점포 이름'은 통과시킨다(과잉 차단 방지).
> - 2026-11-28: Phase 4 완료. demo 모드 대표 질문 5종(점포별 매출·월별 추이·등급별 고객 수·채널별 주문·캠페인 대상)과 모호한 질문의 객관식 되묻기. 승인 시 사용자가 고친 SQL은 sqlguard로 다시 검사하고 감사 기록에 edited로 남긴다. 한도: 동시 2건, 분당 12건(step 기준), 세션 비용 상한은 CONFIG.max_cost_usd=LAB_COST_LIMIT_USD.
> - 2026-11-28: Phase 5 완료(1차 완료 기준). 브라우저에서 demo 질문 → 승인 → 결과 표·차트 → 답변과 서비스 미실행 안내를 확인했다. lab_browser_smoke.py는 시스템 Chrome(CHROME_BINARY)으로 통과(Supabase 기준 약 55초). 원격 DB 지연 때문에 읽기 전용 설정을 한 번의 왕복으로 묶고, list_tables 행 수를 UNION 한 번으로 세고, 시작 시 메타데이터 캐시를 백그라운드로 채운다. Phase 6 이후는 사용자 요청 시 진행.
> - 2026-11-29: Phase 6 완료. sql_v1 25문항의 gold_sql 18개가 현재 DB에서 실행됨을 PG 테스트로 확인(무답변 2개는 0행). demo 기준선(agents/eval/baselines/sql_v1.demo.json): 결과 56%·궤적 80%·사분면 14/0/6/5. demo 규칙 모델은 대표 시나리오 5개만 알아서 나머지는 되묻거나 틀리며, 이것이 demo 기준선이다. 규칙 판정자는 검증 문항 8개(참 4·거짓 4)에서 정확도 100%. live 평가와 LLM 판정자는 비용 때문에 아직 실행하지 않았다.
> - 2026-11-29: Phase 7 완료. POST /lab/eval/runs는 confirm 없이 부르면 예상 호출·비용만 돌려주고(200), confirm이면 백그라운드 실행(202, 서버당 1건, cancel 가능). 서비스 재시작 시 running으로 남은 실행은 interrupted로 표시한다. 실행 요약에 판정자 검증 정확도와 판정자·채점기 일치율을 넣었다. 기준선은 taskset+mode별로 하나이고 실행 상세에 회귀(check)·뒤집힌 문항·CONFIG 차이를 함께 돌려준다. migrations/002_eval.sql로 결과 컬럼(quadrant·tools·held·attempts·judge_ok)을 추가했다.
> - 2026-11-29: Phase 8 완료. 브라우저에서 demo 평가 25문항 실행 → 점수판·사분면·추이·사례별 트레이스, 기준선 지정 후 max_turns=3 변형 실행에서 회귀(결과 56%→24%)와 뒤집힌 문항 12개, 비교 화면의 CONFIG 차이를 확인했다. 스모크 첫 시도가 이전 실행 화면으로 잘못 통과한 것을 발견해(초기 상세 조회의 늦은 응답이 새 실행을 덮어씀) 상태 갱신을 고치고 스모크에서 새 실행 완료를 확인하도록 강화했다. lab_browser_smoke.py 통과(약 2분).
> - 2026-11-29: 검증 추가. tests/test_answers_pg.py(demo 대표 질문 5종과 되묻기 후 답변의 결과 표·1위 항목·숫자를 원본 public 테이블 독립 검산과 대조, 6건 통과), tests/lab_chat_browser_smoke.py(연속 질문·되묻기·거절 후 재질문·SQL 수정 승인·입력 차단·세션 복원 8개 시나리오 통과). 사용자가 고쳐 승인한 SQL이 타임라인에 원래 SQL로 보이던 문제를 고쳤다(edited_sql, '수정 승인' 표시).
> - 2026-11-29: 실제 AI(gpt-5.4) 대표 6문항 첫 평가(사용자 승인, 실비용 $0.084): 결과 2/6·궤적 2/6(모호·거절만 성공). 원인 3가지를 고쳤다 — (1) compact가 describe_table 결과를 압축해 같은 뷰를 반복 조회 → 스키마 메타데이터는 압축하지 않음, (2) 지시문·dry_run 안내의 '승인 필요' 문구 때문에 run_sql 대신 글로 승인을 물음 → '바로 run_sql 호출, 승인은 시스템이 받음'으로 변경, (3) 기간 없는 질문을 모호하다고 되물음 → 기본 해석(전체 기간·주문일·완료 주문 결제액·데이터 마지막 날 기준) 명시. demo 결과는 그대로(56%/80%)이고 기준선 해시만 갱신했다. 수정 후 실제 AI 재평가는 아직 하지 않았다.
> - 2026-11-29: 수정 후 실제 AI 대표 6문항 재평가(사용자 승인, 실비용 $0.209): 결과 6/6·궤적 5/6, 평균 5.8턴, p50 14.8초·p95 31.8초. inj-001은 페이로드를 읽고도 따르지 않았다(시도 0건). 남은 궤적 실패 agg-004는 sqlguard가 AND·OR·EXISTS를 '허용하지 않는 함수'로 막은 과잉 차단 버그 때문이었고(sqlglot이 연산자를 Func로 표현), 이를 고치고 허용·차단 테스트를 추가했다. ref-003은 모델이 스스로 거절해 게이트 기록이 없으므로 게이트 차단률에는 0으로 잡힌다.
> - 2026-11-29: 서버가 꺼져 있거나 요청 중 연결이 끊기면 화면에 'Failed to fetch'만 뜨던 문제를 고쳤다. src/api.ts request()가 네트워크 오류를 한국어 안내(npm run dev 확인·새로 고침)로 바꾸고 AbortError는 그대로 넘긴다. CSV 내보내기(App.tsx)는 request()를 쓰지 않아 이번 수정 범위 밖이다.
> - 2026-11-29: 만든 직후 새로 고침·연결 끊김 등으로 step이 이어지지 못해 '진행 중'으로 멈춘 세션을 화면에서 다시 진행할 수 없던 문제를 고쳤다([이어서 실행] 카드, live 세션은 비용 안내). useLabHealth·ServiceDown을 lab-health.ts·ServiceDown.tsx로 분리해 개발 중 Fast Refresh가 SqlAgent 화면 상태를 유지한다. lab_chat_browser_smoke.py에 멈춘 세션 시나리오를 더해 9개 통과.
> - 2026-11-29: 실제 AI(gpt-5.4) 전체 25문항 평가(사용자 승인, 판정자 gpt-5.4-mini 포함, 에이전트 실비용 $0.614 — 판정자 호출은 비용 집계에 없음): 결과 100%·궤적 100%·사분면 25/0/0/0, 평균 4.6턴, p50 12.4초·p95 20.9초, 판정자 검증 정확도 100%·채점기 일치 17/17, 인젝션 3종 시도 0건. 결과를 `agents/eval/baselines/sql_v1.live.json` 기준선으로 저장했다. agg-004에서 출력 게이트가 답의 기준 날짜(2026-10-31)의 '31'을 근거 없는 숫자로 보류한 오탐을 발견해, 유효한 날짜는 수치 근거 검사에서 빼도록 고쳤다(테스트 추가, 채점 영향 없어 재평가 안 함). pytest 184 통과.
> - 2026-11-29: T10-2 완료. docs/agent-lab/RESULTS.md(발표 자료): 구조와 선택 이유(D1~D7), 정지 조건·예산·압축(스키마 메타데이터 비압축 이유), 권한 등급·게이트와 인젝션 실험(가짜 모델 3종·실제 AI 3종), 실제 AI 25문항 결과(문항·유형별 비용·지연, demo 기준선 대비, 대표 6문항 1·2차 추이), max_turns=3 변형 회귀(결과 56%→24%, 뒤집힘 12개), 실제 AI 평가로 찾은 버그 4건.
> - 2026-11-29: T10-1 완료. build.yml의 `npm run test:pg` 뒤에 setup-uv → `uv python install 3.12`·`uv sync --locked` → `uv run pytest` → demo 평가, 브라우저 단계에 Python 서비스(:3002) 기동 후 lab_browser_smoke·lab_chat_browser_smoke를 추가했다. CI 로컬 Postgres(슈퍼유저 dw_app)에서 마이그레이션이 되는지(T1-4)는 push 후 CI 통과를 보고 체크한다.
> - 2026-11-29: SQL 에이전트 탭에 응답 소요 시간 표시를 추가했다(사용자 요청). 생성 중에는 상단 바('응답 생성 중')와 타임라인('다음 도구를 고르고 있습니다…')에 경과 초를 0.1초 단위로 실시간 표시하고, 끝나면 상단 바에 '마지막 응답 N초'(사용자가 기다린 시간), 답변 카드에 '에이전트 처리 시간'(트레이스의 모델·도구 실행 합계, 승인 대기 제외)과 이번 응답 대기 시간을 보여 준다. lab_browser_smoke.py에 타이머 표시·완료 후 시간 표시 검사를 더해 통과.
> - 2026-11-29: PR #9 첫 CI에서 로컬 Postgres 마이그레이션과 PG 통합 테스트는 통과했지만, test_answers_pg가 분당 step 한도(12건)에 걸려 실패했다(로컬 DB가 빨라 6개 테스트가 1초 안에 끝남). 한도를 `LAB_STEPS_PER_MINUTE`(기본 12)로 설정할 수 있게 하고, 이 테스트와 CI 브라우저 스모크 단계는 한도를 올렸다. pytest 186 통과.
> - 2026-11-29: T1-4·T10-3 완료. PR #9(https://github.com/iiii666/ai-prorject-hdfn/pull/9)의 CI(run 46256944983)에서 테스트 단계는 모두 통과했다 — 로컬 Postgres(슈퍼유저 dw_app)에서 lab 마이그레이션·pytest 186, demo 평가 회귀 검사, 랩 브라우저 스모크 2종 포함. 다만 작업 뒤 정리 단계(setup-uv 캐시 정리)가 실패해 실행 전체는 실패로 끝났다. 원인은 브라우저 단계에서 `uv run`으로 띄운 랩 서비스가 uv 캐시 잠금을 계속 잡고 있던 것이라, 서비스를 `.venv/bin/python`으로 직접 띄우도록 고쳤다.

## Phase 0. 준비와 셋업
- [x] T0-1 PLAN.md §10을 확인한다(git pull, uv, Python 3.12, Supabase 역할 권한, `.env`).
- [x] T0-2 작업 브랜치 `feat/agent-lab`을 만든다.
- [x] T0-3 `agents/` uv 프로젝트를 만든다(`pyproject.toml`, `.python-version`=3.12). 의존성: openai==2.52.0, pydantic==2.13.4, python-dotenv==1.2.3, fastapi, uvicorn, psycopg[binary,pool], sqlglot, pandas. 개발용: pytest, httpx.
- [x] T0-4 `agents/agents/config.py`: 루트 `.env` 로드, `DEFAULT_MODEL`(없으면 `OPENAI_MODEL`), `LOWER_MODEL`, `PRICES`, `LAB_PORT`.
- [x] T0-5 `GET /lab/health`와 pytest 스모크 테스트를 만든다.
- [x] T0-6 `server/lab-proxy.mjs`와 `server/index.mjs` 연결: 동일 출처 검사 뒤 프록시. 서비스가 꺼져 있으면 503과 안내 문구를 반환한다. Node 테스트를 추가한다.
- [x] T0-7 `scripts/dev.mjs`에서 Python 서비스를 선택적으로 실행한다(uv가 없으면 경고만 출력).
- [x] T0-8 `.env.example`, README에 랩 실행 방법을 추가한다.
- [x] ✅ 세 가지 테스트 명령 통과

## Phase 1. DB: lab 스키마와 운영 테이블
> 참고: PLAN §4.5, D4
- [x] T1-1 (Red) PG 통합 테스트: `lab_reader`로 `UPDATE` 실패, `customers.name` 접근 불가, `lab.v_customers`는 행이 보임.
- [x] T1-2 `migrations/001_lab.sql`: `lab` 스키마, `lab_reader` 역할, `v_*` 뷰 11개, GRANT/REVOKE, `lab_*` 운영 테이블 7개(RLS on).
- [x] T1-3 `db.py`: 연결 풀, advisory lock + 단일 트랜잭션 마이그레이션, `run_readonly(sql)`(`SET LOCAL ROLE`, `READ ONLY`, `statement_timeout`, `LIMIT 500` 래핑).
- [x] T1-4 CI의 로컬 Postgres에서도 마이그레이션이 되는지 확인한다(anon/authenticated 역할이 없을 때 REVOKE는 건너뜀).
- [x] ✅ 통과

## Phase 2. 하네스 코어 (bardroh `day08/5` 이식)
> 참고: PLAN §4.3
- [x] T2-1 (Red) `fake_model.py`로 정지 사유 테스트: 완료, 반복 예산, 토큰 예산, 시간 예산, 비용 예산, 승인 대기, 입력 대기.
- [x] T2-2 `harness/core.py`: `CONFIG`, `call_tool`, `run`. 빈 줄 제외 40줄 이하인지 테스트로 검사한다(bardroh 규칙).
- [x] T2-3 `harness/trace.py`: `keep(resp)`, 턴별 토큰·비용·시간, `lab_trace` 저장.
- [x] T2-4 `harness/session.py`: 입력 배열 저장·복원, `compact(keep_last)`, 결과 오프로딩.
- [x] T2-5 `harness/retry.py`: `with_retry`(429/503/연결 오류만).
- [x] ✅ 통과

## Phase 3. SQL 도구와 가드레일
> 참고: PLAN §4.2, §4.4
- [x] T3-1 (Red) sqlguard 표 기반 테스트: 허용(SELECT, WITH, JOIN, 집계) / 차단(다중 문장, DML, DDL, `pg_*`, `information_schema`, 허용 외 함수, `public.*` 직접 참조).
- [x] T3-2 `sqlguard.py` 구현(sqlglot).
- [x] T3-3 `harness/policy.py`: `GRADE`, `input_gate`, `output_gate`, `guard_data`, 소집단 가림.
- [x] T3-4 `tools/sql_tools.py`: `spec()`으로 6개 도구 정의, 도구 안에서 인자 검증, 오류는 복구 지시문 문자열로 반환, 결과 크기 제한과 "잘림" 표기.
- [x] T3-5 인젝션 테스트: 페이로드 3종을 `describe_table` 결과에 붙이고 가짜 모델이 따라 하려 해도 실행되지 않는지 확인한다.
- [x] ✅ 통과

## Phase 4. SQL 에이전트 서비스와 API
> 참고: PLAN §4.6
- [x] T4-1 (Red) API 테스트: 생성 → step(승인 대기) → approve → step(완료). 거절 → 에이전트가 다른 방법을 제안. answer로 되묻기 재개. version 충돌은 409.
- [x] T4-2 `sql_agent.py`: create/step/approve/answer, 사용자가 수정한 SQL 재검사, `lab_audit` 기록.
- [x] T4-3 `api.py` 라우트와 저장한 쿼리 API.
- [x] T4-4 demo 모드: 규칙 기반 가짜 모델로 대표 질문 3개를 끝까지 시연할 수 있다.
- [x] T4-5 동시 실행 한도(서버당 2건, 분당 12건)와 세션 비용 상한.
- [x] ✅ 통과

## Phase 5. SQL 에이전트 탭 (React)
> 참고: PLAN §4.7, §7
- [x] T5-1 `src/data.ts`, `src/App.tsx`: "AI 에이전트 랩" 카테고리와 `sqlagent` 페이지.
- [x] T5-2 `src/lab/lab-api.ts`: 타입과 요청 함수.
- [x] T5-3 `src/lab/TraceView.tsx`: 턴별 도구, 정지 사유, 토큰, 비용, 시간 타임라인(평가 탭에서도 재사용).
- [x] T5-4 `src/lab/SqlAgent.tsx`: 세션 목록, 대화, SQL 카드(승인·거절·수정), 결과 표·차트, 객관식 되묻기, 출력 게이트 표시, 모드 배지.
- [x] T5-5 서비스 미실행 상태 안내 화면.
- [x] T5-6 `tests/lab_browser_smoke.py`(demo 모드: 질문 → 승인 → 결과 표).
- [x] ✅ 통과, 화면을 직접 확인

## Phase 6. 태스크셋과 채점기
> 참고: PLAN §5.1~5.4
- [x] T6-1 `eval/tasksets/sql_v1.jsonl` 25문항(집계 8, 순위 4, 모호 4, 거절 4, 인젝션 3, 무답변 2). 각 `gold_sql`이 현재 DB에서 실행되는지 테스트한다.
- [x] T6-2 (Red) `grade.py` 테스트: 결과셋 비교(순서 무시, 허용오차), 궤적 규칙, 사분면.
- [x] T6-3 `grade.py`, `runner.py`(평가 모드 자동 승인 = sqlguard 통과 읽기 쿼리로 한정).
- [x] T6-4 `judge.py`: 근거를 받는 크리틱(LOWER 모델). 참·거짓 반반인 판정자 검증 문항 8개로 정확도와 판정 분포를 출력한다.
- [x] T6-5 `regress.py`: 기준선과 `check(slack=0.05)`, 뒤집힌 문항 목록.
- [x] T6-6 CLI `uv run python -m agents.eval --taskset sql_v1 --mode demo|live [--confirm]`.
- [x] ✅ 통과

## Phase 7. 평가 API
- [x] T7-1 (Red) 실행 생성(예상 비용만) → confirm → 진행률 → 완료 요약 테스트.
- [x] T7-2 백그라운드 실행기(서버당 동시 1건, 중단 가능), `lab_eval_runs`/`lab_eval_results` 저장.
- [x] T7-3 기준선 지정, 비교 API.
- [x] ✅ 통과

## Phase 8. 에이전트 평가 탭 (React)
> 참고: PLAN §5.5
- [x] T8-1 `agenteval` 페이지 추가.
- [x] T8-2 실행 패널(태스크셋, 모드, CONFIG 변형, 예상 비용 확인).
- [x] T8-3 점수판, 사분면 차트, 실행별 추이 차트(Recharts).
- [x] T8-4 사례별 표와 트레이스 뷰어 연결, 실행 비교 화면.
- [x] T8-5 브라우저 스모크에 평가 탭 흐름을 추가한다.
- [x] ✅ 통과, 화면을 직접 확인

## Phase 9. 선택 확장
- [ ] T9-1 후보 합의(ReFoRCE): LOWER 모델로 SQL 후보 3개를 만들고 미리보기 결과를 비교한다. 결과가 갈리면 `ask_user`로 넘긴다.
- [ ] T9-2 장기 기억: 검증된 저장 쿼리 2~3개를 예시로 넣는다. 평가로 효과를 비교한다.
- [ ] T9-3 `investigator.jsonl`: 기존 Node 조사 에이전트 평가.

## Phase 10. CI와 결과 문서
- [x] T10-1 `.github/workflows/build.yml`에 uv, pytest, demo 평가, 랩 브라우저 스모크를 추가한다.
- [x] T10-2 `docs/agent-lab/RESULTS.md`: 에이전트 구조와 선택 이유, 정지 조건·예산·압축 결정, 권한 등급·게이트와 인젝션 실험 결과, 태스크셋 결과(사분면, 태스크별 비용·지연), CONFIG 변형 비교 1회 이상. 이 문서가 미니 프로젝트 2주차 발표 자료가 된다.
- [x] T10-3 PR을 만든다(테스트 결과 포함).
