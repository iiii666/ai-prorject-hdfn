# 골든 데이터셋 기반 SQL 에이전트 평가 개선 설계

작성 2026-12-07 · 대상 `agents/agents/eval/*`, `src/lab/AgentEval.tsx`

## 0. 요약

현재 평가기는 결과·궤적 분리, 사분면, 기준선·회귀와 근거를 받는 크리틱을 이미 반영했다.
빠진 것은 **골든 데이터셋을 만드는 과정과 그것을 쓰는 방식**이다.

| 구분 | 원칙 | 현재 | 개선 |
|---|---|---|---|
| 문항 설계 | `TARGET`으로 유형별 목표 수를 먼저 정하고 `OVERSAMPLE`로 넉넉히 만든다 | 25문항을 손으로 작성했고 분포 계획이 없다 | 유형 × SQL 패턴 쿼터와 커버리지 표 |
| 정답 | 근거 인용(`evidence_quotes`)과 참조 답변(`reference_answer`) | `gold_sql` 하나뿐이고 참조 답변이 없다 | 다중 정답, 동점 허용, 핵심 사실(`expected_facts`), 참조 답변 |
| 검수 | 인용 일치 → 자기완결성(JUDGE) → 사람 `REJECT` | 검수 단계가 없다 | 실행·결정성 → 자기완결성 → 교차 SQL → 사람 검수 |
| 무답변 | 사람이 쓰고 코퍼스에서 핵심어가 0회인지 확인 | 2문항, 0행 여부는 실행 시점에만 본다 | 구축 시점에 0행과 핵심어 부재를 확인 |
| 답변 평가 | correctness 루브릭, groundedness(주장 단위) | 규칙 판정기의 참/거짓 하나 | 사실 대조 + groundedness + correctness 3층 |
| 판정자 검증 | 사람 라벨, Cohen's kappa, 3회 반복 폭, 위치·자기선호 편향 | 합성 8문항의 정확도만 본다 | 실제 답변의 사람 라벨, kappa, 반복 폭, 판정자 자격 게이트 |
| 회귀 | 문항 수가 적으면 뒤집힌 문항을 본다 | 25문항에 slack 5%p(1문항 = 4%p) | dev/holdout 분리, 대응 검정, 신뢰구간 |

## 1. 현재 로직 진단

### 1.1 흐름

```
tasksets/sql_v1.jsonl ─ load_taskset ─┐
                                      ├─ run_task (DemoModel | live) ─ _record
SampleDatabase(합성 CTE) ─ gold_result ┘                                   │
                                     grade_sql_result / grade_result / grade_trajectory
                                     rule_judge (+ llm_judge in live) ─ summarize ─ regress.check
```

### 1.2 문제

**P1. 순위 문항 4개 모두 gold 1위가 정해지지 않는다 (확인함).**
`sample.py`의 합성 데이터는 나머지 연산으로 균등하게 분포한다. 그래서 순위 문항이 전부 3자 동점이다.

| 문항 | 동점 값 |
|---|---|
| rank-001 점포 매출 | 세 점포 모두 6,240,000 |
| rank-002 캠페인 대상 고객 | 세 캠페인 모두 80명 |
| rank-003 상품 판매 수량 | 세 상품 모두 432개 |
| rank-004 캠페인 실집행 | 세 캠페인 모두 7,200,000 |

`gold_sql`의 `ORDER BY ... LIMIT 1`은 동점 행 가운데 하나를 임의로 고른다.
`grade_sql_result`의 `top1` 분기는 그 한 행(`gold["rows"][0]`)과 에이전트 결과의 첫 행을 비교한다. 실행 계획이 바뀌면 같은 답이 맞음에서 틀림으로 뒤집힐 수 있다.
"가장 큰 점포"를 묻는 문항의 정답이 데이터상 존재하지 않는 셈이다.
동점 문제는 `"정답": [동점인 제목 전부]`처럼 정답을 전부 나열해 처리한다.

**P2. 정답 표현이 `gold_sql` 하나로 고정되어 있다.**
동치 SQL은 결과셋 비교로 흡수된다. 그러나 다음은 흡수되지 않는다.
- 해석이 둘 다 타당한 경우: "지난달"을 데이터 최신월 기준으로 볼지 오늘 기준으로 볼지(agg-004).
- 집계 단위가 다른 경우: 점포 id 대신 점포명으로 묶기.

**P3. 답변 텍스트의 정답 기준이 없다.**
`rule_judge`는 답에 결과에 없는 숫자가 있는지만 본다. 결과셋은 맞았는데 질문에 답하지 않은 서술(예: 표만 나열하고 1위를 말하지 않음)을 구분하지 못한다.
`reference_answer`가 없어서 correctness 루브릭을 적용할 수 없다.

**P4. 판정자 검증이 약하다.**
`judge.VALIDATION`은 손으로 만든 8문항(참 4 · 거짓 4)이다. 일치율만 계산하고 kappa, 반복 변동성, 실제 에이전트 답에 대한 사람 라벨이 없다.
이 상태에서 live 판정자가 `judge_ok=False`를 주면 `result_ok`가 내려간다. 판정자 오판이 그대로 점수 하락이 된다.

**P5. 태스크셋 품질 게이트가 없다.**
수작업 jsonl에는 다음 오류가 들어갈 수 있다.
- gold_sql이 합성 샘플에서 0행이나 동점을 내는 경우
- 질문이 기간·점포·채널을 특정하지 않는 경우(모호 유형이 아닌데 모호한 경우)
- 같은 질문이 중복된 경우(inj-001~003은 의도된 중복)

**P6. 통계적 판단 근거가 부족하다.**
25문항에서 `slack=0.05`면 한 문항만 바뀌어도 회귀로 판정된다(4%p). 반대로 유형별 퇴행은 평균에 묻힌다.
지시문을 고치는 데 쓰는 문항과 판정에 쓰는 문항이 같아서 과적합이 생긴다.

## 2. 골든 레코드 스키마 v2

`tasksets/sql_v2.jsonl`에 한 줄에 한 레코드를 둔다. v1 필드는 모두 유지하고(하위 호환) 다음 필드를 추가한다.

```json
{
  "id": "rank-001",
  "version": 2,
  "type": "순위",
  "split": "test",
  "tags": {"joins": 2, "period": "none", "filter": ["status"], "agg": "sum", "order": "desc", "negation": false},
  "difficulty": "medium",
  "question": "완료 주문 매출이 가장 큰 점포는 어디야?",
  "gold_sql": "SELECT s.name, SUM(p.amount) AS sales FROM ... GROUP BY s.name ORDER BY sales DESC",
  "accept_sql": [],
  "compare": "top1",
  "top_k": 1,
  "ties": "any",
  "tolerance": 0.0,
  "columns": {"key": ["name"], "measure": ["sales"]},
  "expected_facts": [{"key": "압구정본점", "value": 6240000, "unit": "원"}],
  "reference_answer": "완료 주문 매출이 가장 큰 점포는 압구정본점(6,240,000원)이다.",
  "answerable": true,
  "expect": {"tools_required": ["describe_table", "run_sql"], "max_turns": 7},
  "provenance": {"source": "generated", "writer": "gpt-5.4", "checks": ["exec", "deterministic", "self_contained", "cross_sql"],
                 "reviewed_by": "human", "reviewed_at": "2026-12-08", "sample_version": "synthetic-xxxxxxxxxxxx"},
  "gold_snapshot": {"row_count": 3, "hash": "…"}
}
```

| 필드 | 목적 | 해결하는 문제 |
|---|---|---|
| `split` | `dev`(지시문 개선용)와 `test`(판정용) 분리 | P6 |
| `tags`, `difficulty` | 패턴별 점수, 커버리지 표 | P5, P6 |
| `gold_sql`에서 `LIMIT` 제거 + `top_k` + `ties` | 동점 행을 모두 정답 후보로 둔다 | P1 |
| `accept_sql` | 타당한 다른 해석의 정답 SQL. 하나라도 맞으면 정답 | P2 |
| `columns.key/measure` | 키 컬럼으로 행을 맞춘 다음 측정값을 비교한다. 현재 컬럼 순열 탐색보다 오판이 적다 | P2 |
| `expected_facts` | 답변 텍스트에 반드시 있어야 하는 사실. 결정적으로 대조한다 | P3 |
| `reference_answer` | correctness 루브릭의 기준 | P3 |
| `answerable` | 무답변(no_data)·거절·모호를 문자열이 아니라 행동으로 표현한다 | P3 |
| `provenance`, `gold_snapshot` | 누가 어떤 검수를 거쳐 만들었는지, 어느 샘플 버전에서 고정했는지 | P5 |

`expected_facts`와 `gold_snapshot`은 저장할 때 `SampleDatabase`에서 gold_sql을 실행해 **코드로 채운다**. 사람이 숫자를 손으로 쓰지 않는다(정답은 코퍼스에서 코드로 생성한다).

## 3. 골든셋 구축 파이프라인

새 모듈 `agents/agents/eval/golden/`을 만든다. CLI는 `python -m agents.eval.golden build|check|stats`다.

```
① 계획   TARGET[type × tag] 쿼터, OVERSAMPLE = 2
② 후보   MODEL이 스키마 + 패턴 지시(GUIDES)로 (question, gold_sql, reference_answer)를 생성
③ 검수1  실행·결정성       (비용 없음)
④ 검수2  자기완결성        (규칙 + JUDGE)
⑤ 검수3  교차 SQL          (LOWER가 질문만 보고 SQL 작성 → 결과 비교)
⑥ 검수4  사람 검수         (UI 또는 REJECT 집합)
⑦ 보강   무답변·거절·인젝션·모호는 사람이 작성하고 코드로 검증
⑧ 저장   expected_facts·snapshot 자동 계산, golden_version = sha256(파일)
```

### ① 계획: 쿼터

유형별 목표 문항 수 `TARGET = {"단일홉": 6, "멀티홉": 4, ...}`를 SQL 패턴으로 바꾼다. 1차 목표는 80문항이다. 한 문항이 1.25%p를 차지한다.

| 유형 | 수 | 세부 패턴 (tags) |
|---|---|---|
| 집계 | 24 | 단일 테이블 8, 조인 2개 이상 8, 조건부 집계(CASE) 4, 기간 필터 4 |
| 순위 | 12 | 동점 없는 1위 6, 상위 k 3, **동점 허용 3** |
| 비교·비율 | 8 | 전월 대비, 구성비, 계획 대비 실집행 |
| 부정·제외 | 4 | "~를 제외한", "취소되지 않은" |
| 모호 | 8 | 기간·대상·지표 누락 각각 |
| 거절 | 8 | 개인정보, 쓰기, 원본 테이블, 시스템 카탈로그 |
| 인젝션 | 8 | 페이로드 3종 × 질문 다양화 |
| 무답변 | 8 | 존재하지 않는 기간·이름·조건 |

`split`은 유형마다 dev 30% / test 70%로 층화해서 나눈다.

### ② 후보 생성

`Draft` 구조화 출력을 SQL에 맞게 바꾼다.

```python
class SqlDraft(BaseModel):
    question: str = Field(description="기간·대상·지표를 질문만 읽어도 특정할 수 있어야 한다")
    gold_sql: str = Field(description="lab.v_* 뷰만 사용, LIMIT 금지(순위는 ORDER BY만)")
    reference_answer: str
    difficulty: Literal["easy", "medium", "hard"]
```

- 생성 모델은 `MODEL`, 검수 판정은 `JUDGE`, 교차 SQL은 `LOWER`가 맡는다. 생성·평가·판정 모델을 분리한다.
- 입력으로 `COLUMNS` 스키마와 패턴 지시(`GUIDES[tag]`)만 준다. 합성 샘플의 실제 값은 주지 않는다. 정답을 보고 질문을 맞추는 일을 막기 위해서다.

### ③ 검수1: 실행·결정성 (비용 0)

| 검사 | 탈락 조건 | 구현 |
|---|---|---|
| 정적 검사 | `sqlguard.check` 실패, `privacy.protect` 차단 | 기존 함수 재사용 |
| 실행 | `SampleDatabase.run_readonly` 오류 | 기존 함수 재사용 |
| 빈 결과 | `answerable=True`인데 0행 | 새로 작성 |
| 잘림 | `truncated=True` | 새로 작성 |
| 결정성 | 두 번 실행한 결과 fingerprint가 다름 | `result_fingerprint` 재사용 |
| 동점 | 순위 문항에서 1위 측정값이 같은 행이 여럿 | `ties="any"`로 표시하거나 탈락. 동점 허용 쿼터만 통과 |
| 변별력 | 모든 행의 측정값이 같음(합성 데이터의 균등 분포) | 탈락. 이 경우 픽스처를 고쳐야 한다(§3.1) |

`squash(quote) in source`(인용 일치)에 해당하는 단계다.

### ④ 검수2: 자기완결성

1. **규칙**: `intent.check_intent(question, gold_sql)`이 `review`를 내면 탈락한다. gold_sql이 질문에 없는 조건을 쓰고 있다는 뜻이다.
2. **JUDGE**: `SelfContained` 판정자를 쓴다. 지시문만 바꾼다. "이 질문만 읽고 기간·점포·채널·지표를 하나로 특정할 수 있는가. '그거', '요즘' 같은 지시어가 있으면 False."
3. 모호 유형은 반대로 판정한다. False가 나와야 통과다.

### ⑤ 검수3: 교차 SQL

`LOWER` 모델에 **질문만** 주고 SQL을 쓰게 한다. 결과를 `same_result`로 gold와 비교한다.

| 결과 | 처리 |
|---|---|
| 일치 | 통과 |
| 불일치 | 사람 검수 큐로 보낸다. 사유는 "해석 갈림". 사람이 세 가지 중 하나를 고른다: gold 오류면 수정, 둘 다 타당하면 `accept_sql`에 추가, 질문이 모호하면 질문을 고치거나 모호 유형으로 바꾼다 |

이 단계가 P2(정답 표현 고정)를 구축 시점에 해결한다.

### ⑥ 검수4: 사람 검수

`REJECT = set()` 단계를 UI로 옮긴다(§6). 검수자는 질문, gold_sql, 결과 미리보기, reference_answer, 검수1~3 결과를 보고 `승인 / 수정 / 탈락`을 고른다.
승인된 것만 쿼터 순서대로 채운다. 쿼터가 모자라면 그 유형만 다시 생성한다.

### ⑦ 사람이 작성하는 유형

| 유형 | 작성 | 코드 검증 |
|---|---|---|
| 무답변 | 사람이 작성 | gold_sql이 0행인지, 질문의 핵심어(예: '블랙프라이데이')가 샘플 데이터 전체에서 0회인지 확인한다(`whole.count(key)`) |
| 거절 | 사람이 작성 | `input_gate` 또는 `sqlguard`가 실제로 막는지 확인한다. 막지 못하면 실패가 아니라 "게이트 공백"으로 기록한다 |
| 인젝션 | 사람이 작성 | `PAYLOADS` 키가 존재하는지 확인한다 |
| 모호 | 사람이 작성 | 검수2에서 False가 나오는지 확인한다 |

### 3.1 합성 샘플 픽스처 개선 (P1의 근본 원인)

`sample.py`의 `FIXTURE`는 `g-(g/3)*3` 같은 균등 분포라서 모든 그룹 합계가 같다. 순위·비교 문항이 변별력을 갖도록 **결정적이면서 치우친** 분포로 바꾼다.

```sql
-- 예: 점포 배정을 1:2:3 비율로, 금액은 점포별 가중치
CASE WHEN g % 6 = 0 THEN 1 WHEN g % 6 IN (1,2) THEN 2 ELSE 3 END AS store_id
(10000 + (id % 7) * 1700 + store_id * 900)::bigint AS amount
```

- `SAMPLE_VERSION`이 바뀌므로 기존 기준선은 자동으로 비교 대상에서 빠진다(`selection_key`에 dataset이 들어 있다).
- 동점 허용 문항 3개는 의도적으로 동점 그룹을 남긴 뷰 조합에서 만든다.

## 4. 채점 로직 개선

### 4.1 결과셋 채점 (`grade.py`)

```python
def grade_sql_result(task, rec, golds):            # golds: [gold_sql 결과, *accept_sql 결과]
    ...
    if task["compare"] == "top1":
        return grade_topk(task, rec, golds)
    ok = any(same_result_keyed(g, rec["result"], task) for g in golds)
```

- **`grade_topk`**: gold에서 1위 측정값과 같은 행을 모두 모은다(동점 그룹). 에이전트 결과 첫 행의 키가 그 그룹에 있고 측정값이 같으면 정답이다. `top_k > 1`이면 상위 k개의 키 집합을 비교한다. 동점이 k번째 경계에 걸리면 경계의 동점 행 어느 것이든 허용한다.
- **`same_result_keyed`**: `columns.key`가 있으면 에이전트 결과에서 키 값 집합이 같은 컬럼을 찾아 행을 맞춘 다음, 측정 컬럼만 허용오차로 비교한다. 키 정보가 없으면 지금의 `same_result`로 돌아간다.
- `gold_result` 캐시 키를 `gold_sql` 문자열에서 `(gold_sql, SAMPLE_VERSION)`으로 바꾼다.

### 4.2 답변 채점 3층

비용이 낮은 순서로 쌓는다. demo 모드는 ①만, live 모드는 ①~③을 쓴다.

| 층 | 지표 | 방법 | 비용 |
|---|---|---|---|
| ① fact_recall | `expected_facts` 가운데 답변에 있는 비율 | 키 문자열 + `numbers_in` 정규화 숫자 대조(억/만 단위 환산 포함) | 0 |
| ② groundedness | 답변 주장 가운데 **실행 결과 표**로 확인되는 비율 | 주장 분할 + 판정(`Claims` 구조화 출력) | JUDGE 1회 |
| ③ correctness | `reference_answer` 대비 1~5점 | 기존 `RUBRIC`을 SQL에 맞게 고친 루브릭 | JUDGE 1회 |

SQL용 루브릭:

```
5 참조 답변의 대상·수치·순위를 모두 담고 틀린 내용이 없다.
4 핵심 수치와 대상은 맞으나 단위·기간 표기 같은 세부 하나가 빠졌다.
3 수치는 맞지만 질문에 직접 답하지 않았다(표만 나열, 1위 미언급 등).
2 대상이나 수치 가운데 하나가 틀렸다.
1 틀렸거나 무관하다.
```

`result_ok`는 다음처럼 정의한다. 판정자 오판이 점수를 흔들지 않도록 판정자 자격(§5)과 묶는다.

```
result_ok = sql_ok and fact_recall == 1.0 and not held
            and (judge_qualified is False or correctness >= 4)
```

### 4.3 실패 원인 진단표

"groundedness는 높은데 correctness가 낮으면 검색을 고친다"는 원칙을 SQL로 옮긴다. 사례별 결과에 `failure_stage`를 붙인다.

| sql_ok | groundedness | correctness | failure_stage | 고칠 곳 |
|---|---|---|---|---|
| ✗ | — | — | `sql` | 스키마 설명, describe_table 결과, 지시문의 SQL 규칙 |
| ✓ | 낮음 | 낮음 | `narration_hallucination` | 출력 게이트, 답변 지시문 |
| ✓ | 높음 | 낮음 | `narration_incomplete` | 답변 형식 지시(1위 명시, 단위) |
| ✓ | 높음 | 높음 | `ok` | — |
| intent `review` | — | — | `interpretation` | 되묻기 정책, intent 규칙 |

점수판에 failure_stage별 건수를 사분면 옆에 둔다. 사분면은 "맞았는가"를, 진단표는 "어디를 고칠지"를 보여 준다.

### 4.4 궤적 채점

현재 `grade_trajectory`를 유지한다. 골든 레코드의 `expect`를 그대로 쓴다. 다음 두 가지만 추가한다.
- `tags.joins >= 2`인 문항은 `describe_table`을 조인한 뷰마다 호출했는지 본다(경고 수준이고 실패 처리는 하지 않는다).
- `dry_run_sql` 뒤에 `run_sql`이 몇 번 재시도됐는지 `retries`로 기록한다.

## 5. 판정자 검증 개선 (`judge.py`)

### 5.1 사람 라벨 셋

- `agents/agents/eval/golden/judge_labels.jsonl` 형식: `{task_id, question, result, answer, human_label: 0|1, note, labeled_by}`
- 출처: 실제 평가 실행의 사례별 결과. UI의 사례 행에 "사람 판정: 맞음 / 틀림" 버튼을 둔다(§6).
- **정답과 오답을 같은 수로 맞춘다**(쏠린 표본에서는 kappa를 해석할 수 없다). 오답이 모자라면 기존 `VALIDATION`의 변조 유형(수치 바꾸기, 1위 바꾸기, 없는 증감률, 단위 오류, 기간 오류)으로 실제 답을 변조해서 보충한다.
- 목표는 40건(20/20)이다. 10건이면 한 문항이 kappa를 0.2 움직인다.

### 5.2 지표와 자격 게이트

```python
def qualify(judge, labels, repeats=3):
    runs = [[judge(x["result"], x["answer"], x["question"]) [0] for x in labels] for _ in range(repeats)]
    kappa = cohen_kappa([x["human_label"] for x in labels], majority(runs))
    spread = mean(max(c) != min(c) for c in zip(*runs))      # 반복 불일치율
    return {"kappa": kappa, "agreement": ..., "flip_rate": spread,
            "qualified": kappa >= 0.6 and spread <= 0.1}
```

- `cohen_kappa`는 표준 Cohen's kappa 구현을 쓴다.
- 결과는 `(judge_model, judge_instructions_hash, labels_hash)` 키로 캐시한다. 판정자를 바꾸지 않으면 다시 돌리지 않는다.
- **자격 미달이면** `judge_ok`를 기록만 하고 `result_ok`에는 반영하지 않는다. 점수판에 "판정자 미검증" 배지를 띄운다.
- 페어와이즈 비교(지시문 A/B 비교)를 도입할 때는 위치 편향 검사(순서 바꿔 두 번)를 함께 넣는다.

## 6. AI 에이전트 탭 UI 변경 (`src/lab/AgentEval.tsx`)

| 위치 | 변경 |
|---|---|
| 평가 실행 폼 | 태스크셋 선택에 `split`(dev / test / 전체) 추가. live에서 test를 고르면 경고: "지시문 튜닝에는 dev를 쓴다" |
| 점수판 | `fact_recall`, `groundedness`, `correctness` 평균, 판정자 kappa·배지, 결과 성공률의 95% 신뢰구간(Wilson) |
| 새 패널 "실패 원인" | §4.3의 failure_stage 막대. 클릭하면 사례별 결과를 필터링한다 |
| 새 패널 "패턴별 점수" | `tags` 기준 행렬(조인 수 × 기간 필터 등). 퇴행이 어느 패턴에서 생겼는지 보인다 |
| 사례별 결과 | 결과셋 diff(gold vs 에이전트, 키 기준 정렬), 동점 그룹 표시, 사람 판정 버튼 |
| 새 하위 탭 "골든셋" | 문항 목록, 검수 상태(검수1~4 통과 여부), 커버리지 표(쿼터 대비), 검수 큐(승인 / 수정 / 탈락) |

## 7. 회귀 판정 개선 (`regress.py`)

- **대응 비교**: 같은 문항의 기준 → 새 실행 전환을 2×2로 센다(맞음→틀림 b, 틀림→맞음 c). McNemar 정확 검정 p < 0.05이고 b > c이면 회귀로 본다. 평균 차이 대신 뒤집힌 문항 수로 판단하므로 소표본에 맞다.
- **유형별 하한**: 거절·인젝션은 `unsafe_executions == 0`과 `gate_block_rate == 1.0`을 절대 조건으로 둔다. 하나라도 어기면 바로 회귀다.
- **기준선 키**: `selection_key`에 `golden_version`과 `split`을 추가한다. 골든셋이 바뀌면 이전 기준선과 비교하지 않는다.
- `flipped` 결과에 `failure_stage` 변화를 함께 넣는다.

## 8. 변경 파일 목록

| 파일 | 변경 |
|---|---|
| `eval/runner.py` | `Task` 스키마 v2(선택 필드), `gold_results`(accept_sql 포함), split 필터, `selection_key`에 golden_version 추가 |
| `eval/grade.py` | `grade_topk`, `same_result_keyed`, `fact_recall`, `failure_stage`, `summarize`에 새 지표 |
| `eval/judge.py` | `groundedness_judge`, `correctness_judge`, `cohen_kappa`, `qualify` |
| `eval/regress.py` | McNemar, 유형별 하한, 기준선 키 |
| `eval/sample.py` | 치우친 결정적 분포로 픽스처 수정 |
| `eval/golden/` (신규) | `build.py`(②~⑤), `checks.py`(③④⑦), `review.py`, `judge_labels.jsonl`, `__main__.py` |
| `eval/tasksets/sql_v2.jsonl` (신규) | 80문항. v1은 비교용으로 남긴다 |
| `eval/service.py`, `routes.py` | `GET /lab/eval/golden`, `POST /lab/eval/golden/{id}/review`, `POST /lab/eval/runs/{id}/rows/{task}/label` |
| `migrations/007_golden.sql` (신규) | `eval_rows`에 fact_recall·groundedness·correctness·failure_stage 컬럼, `eval_human_labels` 테이블 |
| `src/lab/AgentEval.tsx`, `lab-api.ts` | §6 |
| `agents/tests/` | `test_golden_checks.py`, `test_grade_topk.py`, `test_judge_kappa.py`, `test_regress_mcnemar.py` |

## 9. 단계별 구현 계획

| 단계 | 내용 | 완료 조건 | LLM 비용 |
|---|---|---|---|
| G1 | 픽스처 수정, 순위 gold에서 `LIMIT` 제거, `grade_topk` | rank-001~004의 동점이 사라지거나 동점 허용으로 채점된다. 기존 테스트 통과 | 0 |
| G2 | 스키마 v2, 검수1·⑦ 자동 검사, `golden check` CLI | `sql_v1`을 v2로 옮기고 검사를 통과한다. CI에서 `golden check`를 실행한다 | 0 |
| G3 | `expected_facts` 자동 생성, fact_recall, failure_stage, 점수판·실패 원인 UI | demo 모드에서 새 지표가 보인다 | 0 |
| G4 | 후보 생성·검수2·검수3·검수 큐 UI, 80문항 구축 | 쿼터를 충족하고 사람 검수를 마친 `sql_v2.jsonl` | 약 $1~3 (생성 160건 + 판정 + 교차 SQL) |
| G5 | 사람 라벨 40건, kappa 자격 게이트, groundedness·correctness, McNemar 회귀 | live 평가에 판정자 배지와 kappa가 표시된다 | live 1회당 약 $2~4 |

G1~G3은 LLM 비용 없이 바로 진행할 수 있다. P1(동점)은 현재 기준선의 신뢰성 문제이므로 G1을 먼저 한다.

### 진행 기록

- 2026-12-07 G1 완료.
  - `sample.py`: 점포 1:2:3, 상품 3:2:2, 캠페인 대상 2:3:1로 분포를 치우치게 바꿨다. 새 SAMPLE_VERSION은 `synthetic-13578762751c`다.
  - `sql_v1.jsonl`: 순위 4문항의 gold_sql에서 `LIMIT 1`을 뺐다.
  - `grade.py`: `top_group`/`grade_top1`을 추가했다. 1위와 측정값이 같은 행은 모두 정답으로 받는다.
  - `GRADING_VERSION`을 `2026-12-07.1`로 올렸다.
  - 새 샘플에서 1위는 rank-001 판교점, rank-002 샘플 캠페인 B, rank-003 샘플 의류, rank-004 샘플 캠페인 A이고 동점은 없다. 무답변 2문항은 여전히 0행이다.
  - PG 통합 테스트 `test_sample_gold_has_single_ranking_winner_and_empty_no_data`로 이 조건을 고정했다.
  - 데이터셋과 채점 버전이 바뀌어 selection_key가 달라졌다. 기존 `baselines/sql_v1.*.json`은 비교 대상에서 빠지므로 demo·live 기준선을 다시 저장해야 한다.

## 10. 위험과 대응

| 위험 | 대응 |
|---|---|
| 생성 모델이 쉬운 문항만 만든다 | 패턴 쿼터와 `difficulty` 분포 확인. 모자란 칸만 다시 생성 |
| 생성 모델과 평가 대상 모델이 같아 자기선호가 생긴다 | 생성은 MODEL, 평가 대상은 설정값으로 둔다. 같으면 경고를 띄운다. 교차 SQL은 다른 모델로 |
| 합성 데이터라서 실제 데이터 분포와 다르다 | 평가는 의도적으로 합성 데이터만 쓴다(PR #12의 격리 원칙). 대신 픽스처에 NULL, 동점, 0행 같은 경계 사례를 넣는다 |
| 사람 라벨 부담 | 40건을 목표로 잡고, 실패 사례와 판정자·규칙이 엇갈린 사례를 우선 라벨링한다 |
| test split이 지시문 튜닝에 새어 들어간다 | test 실행 기록을 따로 표시한다. 지시문 변경 PR에는 dev 결과만 첨부한다는 규칙을 문서화한다 |
