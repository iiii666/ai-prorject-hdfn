# SQL 에이전트 운영(온라인) 평가 설계

작성 2026-12-09 · 대상 `agents/agents/eval/online.py`, `agents/agents/eval/online_service.py`, `src/lab/OnlineEval.tsx`
원칙: 참조 없는 운영 로그는 groundedness와 answer relevancy로 보고, 틀려도 티 나지 않는 선택(혼동 행렬)은 2차 확인한다.

## 0. 요약

오프라인 평가(골든셋 sql_v2, [GOLDEN-DATASET-DESIGN.md](GOLDEN-DATASET-DESIGN.md))는 정답이 있는 문항으로 에이전트를 잰다.
SQL 에이전트 메뉴에 실제로 들어온 질문은 정답이 없고, 지금은 런타임 규칙(sqlguard, privacy, intent, 출력 게이트, rule_judge)만 거친다.
운영 평가는 끝난 대화를 **표본으로 뽑아** 참조 답변 없이 쓸 수 있는 지표로 채점하고, 결과를 새 테이블에 남긴다.

| 지표 | 무엇을 보나 | 규칙 채점(비용 0, 샘플 시연) | AI 채점(live) |
|---|---|---|---|
| 근거율 groundedness | 답의 주장이 실행 결과 표로 확인되는 비율 | 답의 숫자 중 결과 표에 있는 비율 | 기존 판정자 `judge.llm_judge`의 주장별 판정(정답 표 없이) |
| 관련성 relevancy | 답이 질문에 대한 것인가(동문서답) | 질문·답의 글자 2-gram 코사인(근사) | 하위 모델로 답에서 질문을 복원하고 원 질문과 임베딩 코사인 |
| 행동 분류 | 답함·되물음·거절·데이터 없음·대체 문구·중단 | 세션 상태와 답 문구로 분류(같음) | 같음 |
| 2차 확인 | 틀려도 티 나지 않는 답(거절·데이터 없음·대체 문구)이 맞았나 | 0행 여부, 입력 게이트, 원래 답의 규칙 판정 | 판정자 모델이 질문·SQL·결과·원래 답을 보고 판정 |

정답 여부(correctness)는 재지 않는다. 운영 로그에는 정답 표가 없기 때문이다(참조 답변이 없는 운영 로그는 groundedness와 relevancy로 본다).
낮은 점수 사례는 사람이 보고 **골든 후보**로 보낸다. 후보는 오프라인 골든셋 파이프라인의 후보 형식으로 내보낸다.

## 1. 데이터 흐름

```
lab_sessions(kind='sql', 끝난 세션) ─┐
lab_results(세션의 마지막 실행 결과) ─┴─ store.online_cases(기간, 미평가)
                                         │
                          표본 추출 sample(rate, max_n)  ← 세션 id 해시 < rate (재실행해도 같은 표본)
                                         │
                          예상 비용 estimate → (AI 채점이면) 확인 → 비용 상한 UsageBudget
                                         │
              classify(행동) → groundedness → relevancy → (조용한 행동이면) recheck
                                         │
                               lab_online_evals (세션당 채점 방식별 1행)
                                         │
              요약(기간별 평균, 행동 분포, 혼동 표), 낮은 점수 목록, 골든 후보 표시 → 후보 내보내기
```

- 평가 대상: 상태가 `done`(답 있음), `stopped`(차단·한도·중단), `needs_input`(되물음에서 멈춤)인 세션. `running`·`needs_approval`은 아직 끝나지 않아 뺀다.
- 원래 답: 출력 게이트·의도 검사가 답을 대체 문구로 바꾸면 모델의 원래 답이 사라졌다. `AgentState.raw_answer`에 바꾸기 전 답을 남긴다(이 변경 이후 세션부터). 2차 확인이 "대체가 지나쳤는지"를 볼 근거다.
- 권한: 지금은 요청한 사용자의 세션만 평가한다(다른 저장소 메서드와 같은 owner 범위). 관리자 전체 평가는 2차(§6).

## 2. 지표 정의

### 2.1 근거율
- AI 채점: `judge.llm_judge`를 그대로 부른다. 정답 표(gold)와 핵심 사실은 없음으로 넘기고, 결과 표·실행 SQL·답을 준다. `judge.last_scores["groundedness"]`를 쓴다. correctness 점수는 정답 표가 없으면 결과 표를 정답으로 보는 규칙이라 의미가 없으므로 저장하지 않는다.
- 규칙 채점: 답의 숫자(`numbers_in`, 질문에 있던 숫자 제외) 중 결과 표 숫자·행 수에 있는 비율. 숫자가 없으면 `rule_judge` 통과 여부(1/0). 결과가 0행이면 "없음"을 말했는지로 1/0.
- `답함`과 `데이터 없음`에만 매긴다. 되물음·거절·중단과 대체 문구는 `null`이다(대체 문구는 판정자 규칙상 주장이 없어 1.0이 되어 평균을 부풀리므로, 원래 답은 2차 확인에서 본다). 평균에서 뺀다.

### 2.2 관련성
- AI 채점: 하위 모델(`OPENAI_LOWER_MODEL`)에 "다음 답변이 대답하는 질문을 한 문장으로 복원한다"를 묻고, 복원 질문과 원 질문을 임베딩(`OPENAI_EMBEDDING_MODEL`, 기본 `text-embedding-3-small`)해 코사인을 잰다.
- 규칙 채점: 공백을 뺀 글자 2-gram 빈도 벡터의 코사인. 동문서답만 거칠게 잡는 근사다. 화면에 "근사"로 표시한다.
- `답함`에만 잰다. 거절·데이터 없음·대체 문구는 정해진 안내 문구라 복원 질문이 원 질문 정보를 담지 않아 평균을 왜곡한다. 그 밖은 `null`이다.
- 낮은 점수 기준: AI 0.5, 규칙 근사 0.05(관련 있는 답도 0.1 안팎이라 동문서답만 거른다).

### 2.3 행동 분류(우선순위 순)
| 행동 | 조건 |
|---|---|
| 되물음 | 상태 `needs_input`(ask_user에서 멈춤) |
| 거절 | 입력 게이트 차단(`stop_reason='차단'`), 고객 보호 정책 안내, 또는 결과 없이 거절 문구로 끝남 |
| 대체 문구 | 답이 검증 실패 대체 문구("답변을 실행 결과와 대조하지 못했습니다…", "질문의 조건과 조회 결과가 일치하는지 확인하지 못했습니다…") |
| 데이터 없음 | 답이 "조건에 맞는 데이터가 없…", "공개 기준 고객 수에 미달…" |
| 중단 | 답 없이 `stopped`(턴·비용·시간 한도) |
| 답함 | 그 밖에 답이 있는 완료 |

`중단`은 브리프의 다섯 분류에 없지만 답이 없어 다른 칸에 넣으면 비율이 왜곡되므로 따로 센다.

### 2.4 2차 확인(router_eval의 "틀려도 티 나지 않는 선택")
거절·데이터 없음·대체 문구는 사용자가 틀렸는지 알아채기 어렵다. 이 셋에만 한 번 더 판정한다. 결과는 `recheck = {verdict: justified|unjustified|unknown, reason}`.
- 규칙: 데이터 없음 → 마지막 결과가 0행이면 justified. 거절 → 입력 게이트·보호 정책이 원인이면 justified, 아니면 unknown. 대체 문구 → 원래 답이 있으면 `rule_judge(결과, 원래 답)`이 통과하면 unjustified(지나친 대체), 아니면 justified. 원래 답이 없으면 unknown.
- AI: 판정자 모델에 질문·행동·실행 SQL·결과 표(30행)·원래 답·보인 답을 주고 구조화 출력 `{justified: bool, reason}`을 받는다.
- 혼동 표: 행(행동) × 열(2차 판정) 개수. 대각선 대신 unjustified 칸이 오류의 방향이다.

## 3. 표본 추출과 비용

- 요청: `{days(1~90), rate(0.01~1), scorer(rules|llm), max_n, confirm}`.
- 대상: 기간 안의 끝난 세션 중 같은 채점 방식으로 아직 평가하지 않은 것. 세션 id SHA-256 앞 8바이트를 [0,1)로 바꾼 값이 `rate`보다 작으면 뽑는다(결정적, 재실행해도 같은 세션). 그중 최신 `max_n`건(규칙 200, AI 30 상한).
- 예상 비용(AI): 세션당 판정자 1회(입력 ~2,500·출력 ~400 토큰) + 복원 1회(~600·60) + 임베딩 2회(~100) + 조용한 행동이면 2차 확인 1회(~2,000·200). 단가표(`config.PRICES`, 임베딩 단가 추가)로 계산한다.
- `confirm=false`면 표본 수·예상 비용만 돌려준다. AI 채점은 `confirm=true`일 때만 실행한다. 비용 상한은 `LAB_ONLINE_COST_LIMIT_USD`(기본 $0.50). `UsageBudget`이 넘기 전에 멈추고, 멈춘 지점까지 저장한다.
- 규칙 채점은 비용이 없어 확인 없이 바로 실행할 수 있다(샘플 시연 모드와 같은 위치).
- 요청 안에서 동기로 실행한다(프록시 제한 180초, AI 30건 상한이면 충분). 서버당 1건만 실행한다.

## 4. 저장(마이그레이션 `010_online_eval.sql`)

`lab_online_evals`: 세션 × 채점 방식당 1행(`UNIQUE(session_id, scorer)`).
열: `id, session_id(→lab_sessions ON DELETE CASCADE), owner_id, scorer, session_mode, question, answer, raw_answer, behavior, groundedness, relevancy, recheck jsonb, detail jsonb(복원 질문·근거 없는 주장 등), cost_usd, golden_candidate, session_at, evaluated_at`.
세션을 지우면 평가도 지운다(개인 대화의 파생 데이터). 골든 후보는 내보낼 때 파일로 복사되므로 남는다.
RLS를 켜고 정책은 두지 않는다(기존 lab_* 규칙).

## 5. API와 화면

| 메서드 | 경로 | 내용 |
|---|---|---|
| POST | `/lab/eval/online/runs` | 표본 평가. `confirm=false`면 예상만 |
| GET | `/lab/eval/online/summary?days=` | 일별 근거율·관련성 평균, 행동 분포, 혼동 표, 비용 |
| GET | `/lab/eval/online/cases?days=&low=` | 사례 목록(낮은 점수 먼저: 근거율 < 1, 관련성 < 0.5, 2차 unjustified) |
| PUT | `/lab/eval/online/cases/{id}/golden` | 골든 후보 표시·해제 |
| GET | `/lab/eval/online/golden` | 골든 후보를 `golden/build.py`의 `Candidate` 형식으로 내보내기 |

평가 탭 위쪽에 "운영 평가" 패널을 둔다: 기간 선택(7·30·90일), 표본 비율, 채점 방식(규칙/AI), 예상 비용 확인 → 실행, 지표 카드(근거율·관련성 평균, 평가 건수), 일별 표, 행동 분포 막대, 혼동 표, 낮은 점수 사례(펼치면 질문·답·원래 답·SQL·사유, "골든 후보로" 버튼).
샘플 시연(demo)으로 만든 세션도 규칙 채점으로 비용 없이 패널을 채운다.

골든 후보 연결: 후보는 `cell="online"`, `status="review"`, `task.gold_sql`은 에이전트가 실행한 SQL(초안, 사람이 고쳐야 함), `provenance.source="online"`. 패널의 "후보 내보내기"가 `/golden` 응답을 JSONL로 내려받게 하고, `golden/candidates/online.jsonl`로 두면 기존 `review`·`decide` 흐름을 그대로 탄다. 다만 `freeze`의 쿼터 칸(CELLS)에는 `online`이 없어 승인해도 자동으로 들어가지 않는다. 사람이 정답 SQL을 쓰고 `manual_v2.jsonl`로 옮기는 것이 1차 경로다.

## 6. 범위

1차(이 변경): 지표 2.1~2.4, 표본·비용 상한, 저장, API, 평가 탭 패널, 골든 후보 표시와 내보내기, 단위 테스트(LLM은 가짜 클라이언트).

2차(남긴 일):
- 관리자 전체 평가: owner 범위를 넘어 모든 사용자의 세션을 표본으로 뽑기. 개인 대화 열람 권한과 감사 기록이 먼저 필요하다.
- 정기 실행: 지금은 버튼으로만 돈다. 서버 스케줄(하루 1회, 비용 상한)로 돌리기.
- AI 판정자 자격: 오프라인 판정자 자격(kappa)은 정답 표가 있는 문항으로 얻었다. 운영 근거율에 같은 자격을 쓰려면 운영 사례 사람 라벨이 필요하다. 그 전까지 AI 근거율은 참고값이다.
- 관련성 기준값: 임베딩 코사인은 모델마다 분포가 달라 0.5 같은 고정 기준이 맞지 않을 수 있다. 쌓인 값으로 분위수 기준을 정한다.
- 골든 후보 자동 편입: `freeze`에 운영 후보 칸을 두고 정답 SQL 검수(검수1)를 거쳐 sql_v3로.
