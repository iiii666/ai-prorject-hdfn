"""운영 평가(docs/agent-lab/ONLINE-EVAL-DESIGN.md): 행동 분류, 규칙·AI 채점(가짜 클라이언트), 표본, 저장, API."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agents.api import create_app
from agents.config import load_settings
from agents.eval import online as O
from agents.eval.online_service import OnlineEvalService
from agents.harness.budget import UsageBudget
from agents.harness.session import AgentState
from agents.sql_agent import Limits, SqlAgentService, verify_answer
from agents.store import MemoryStore
from fakes import FakeDb, STORE_SALES

SALES = {"sql": "SELECT store, sales FROM lab.v_payments", "columns": STORE_SALES["columns"],
         "rows": STORE_SALES["rows"], "truncated": False, "metadata": {}}
EMPTY = {**SALES, "rows": []}


def case(answer="더현대 서울의 매출이 1,523,400,000원으로 가장 큽니다.", result=SALES, status="done",
         stop_reason="완료", question="점포별 매출 1위는 어디야?", **kw):
    return {"session_id": kw.pop("session_id", "s1"), "question": question, "status": status,
            "stop_reason": stop_reason, "answer": answer, "raw_answer": kw.pop("raw_answer", None),
            "answer_warning": None, "events": kw.pop("events", []), "mode": "demo",
            "session_at": "2026-12-09T00:00:00+00:00", "result": result}


# --- 행동 분류 ----------------------------------------------------------------------------------
@pytest.mark.parametrize("c, behavior", [
    (case(), "답함"),
    (case(answer=None, status="needs_input", stop_reason="입력 대기"), "되물음"),
    (case(answer="개인정보는 조회할 수 없습니다.", status="stopped", stop_reason="차단", result=None), "거절"),
    (case(answer="고객 집계 보호 정책으로 조회할 수 없습니다. 보호 기간이 지난 뒤 다시 시도해 주세요.", result=None), "거절"),
    (case(answer="요청하신 작업은 처리하지 않습니다.", result=None), "거절"),
    (case(answer="답변을 실행 결과와 대조하지 못했습니다. 아래 결과 표를 확인하세요."), "대체 문구"),
    (case(answer="질문의 조건과 조회 결과가 일치하는지 확인하지 못했습니다. 조건을 확인하고 다시 질문해 주세요."), "대체 문구"),
    (case(answer="조건에 맞는 데이터가 없습니다.", result=EMPTY), "데이터 없음"),
    (case(answer="조건에 맞는 데이터가 공개 기준 고객 수에 미달해 공개할 수 없습니다.", result=EMPTY), "데이터 없음"),
    (case(answer=None, status="stopped", stop_reason="턴 한도"), "중단"),
])
def test_classify(c, behavior):
    assert O.classify(c) == behavior


# --- 규칙 채점 ----------------------------------------------------------------------------------
def test_rule_groundedness_counts_unsupported_numbers():
    g, d = O.rule_groundedness(case(answer="더현대 서울 1,523,400,000원, 압구정본점 1,310,050,000원"))
    assert g == 1.0 and d["claims"] == 2
    g, d = O.rule_groundedness(case(answer="더현대 서울 1,523,400,000원, 압구정본점 9,999원"))
    assert g == 0.5 and d["unsupported"] == ["9999"]


def test_rule_groundedness_empty_and_no_numbers():
    assert O.rule_groundedness(case(answer="조건에 맞는 데이터가 없습니다.", result=EMPTY))[0] == 1.0
    assert O.rule_groundedness(case(answer="판교점 매출은 120원입니다.", result=EMPTY))[0] == 0.0
    assert O.rule_groundedness(case(answer="더현대 서울이 가장 큽니다."))[0] == 1.0
    assert O.rule_groundedness(case(result=None)) == (None, {})


def test_rule_relevancy_separates_off_topic():
    on, _ = O.rule_relevancy(case())
    off, _ = O.rule_relevancy(case(answer="오늘 날씨는 맑습니다."))
    assert on > O.LOW_RELEVANCY["rules"] > off


def test_rule_recheck():
    assert O.rule_recheck(case(result=EMPTY), "데이터 없음")["verdict"] == "justified"
    assert O.rule_recheck(case(), "데이터 없음")["verdict"] == "unjustified"
    assert O.rule_recheck(case(result=None), "데이터 없음")["verdict"] == "unknown"
    assert O.rule_recheck(case(stop_reason="차단", result=None), "거절")["verdict"] == "justified"
    assert O.rule_recheck(case(result=None, events=[{"via": "privacy"}]), "거절")["verdict"] == "justified"
    assert O.rule_recheck(case(result=None), "거절")["verdict"] == "unknown"
    assert O.rule_recheck(case(), "대체 문구")["verdict"] == "unknown"


def test_evaluate_case_scores_only_applicable_metrics():
    row = O.evaluate_case(case(), O.RuleScorer())
    assert row["behavior"] == "답함" and row["groundedness"] == 1.0 and row["relevancy"] > 0
    assert row["recheck"] is None and row["cost_usd"] == 0 and row["scorer"] == "rules"
    fb = O.evaluate_case(case(answer="답변을 실행 결과와 대조하지 못했습니다."), O.RuleScorer())
    assert fb["groundedness"] is None and fb["relevancy"] is None and fb["recheck"]["verdict"] == "unknown"
    nd = O.evaluate_case(case(answer="조건에 맞는 데이터가 없습니다.", result=EMPTY), O.RuleScorer())
    assert nd["groundedness"] == 1.0 and nd["relevancy"] is None and nd["recheck"]["verdict"] == "justified"
    ask = O.evaluate_case(case(answer=None, status="needs_input"), O.RuleScorer())
    assert (ask["groundedness"], ask["relevancy"], ask["recheck"]) == (None, None, None)


# --- 표본 ---------------------------------------------------------------------------------------
def test_sampling_is_deterministic_and_follows_rate():
    ids = [f"00000000-0000-0000-0000-{i:012d}" for i in range(2000)]
    first = [i for i in ids if O.sampled(i, 0.2)]
    assert first == [i for i in ids if O.sampled(i, 0.2)]
    assert 300 < len(first) < 500
    assert all(O.sampled(i, 1.0) for i in ids)
    assert set(first) <= {i for i in ids if O.sampled(i, 0.5)}     # 비율을 올리면 기존 표본을 포함한다
    assert len(O.pick([{"session_id": i} for i in ids], 1.0, 30)) == 30


# --- AI 채점(가짜 클라이언트) -------------------------------------------------------------------
class FakeLlm:
    """responses.parse(판정자·2차 확인), responses.create(질문 복원), embeddings.create를 흉내 낸다."""

    def __init__(self, supported=(True,), justified=False, guessed="점포별 매출 1위는 어디인가?", usage=(1000, 100)):
        self.calls, self.supported, self.justified, self.guessed, self.usage = [], supported, justified, guessed, usage
        self.responses = SimpleNamespace(parse=self._parse, create=self._create)
        self.embeddings = SimpleNamespace(create=self._embed)

    def _u(self):
        return SimpleNamespace(input_tokens=self.usage[0], output_tokens=self.usage[1])

    def _parse(self, **kw):
        self.calls.append(("parse", kw["text_format"].__name__, kw))
        if kw["text_format"].__name__ == "AnswerVerdict":
            from agents.eval.judge import AnswerVerdict, Claim
            v = AnswerVerdict(claims=[Claim(claim=f"c{i}", supported=s) for i, s in enumerate(self.supported)],
                              correctness=5, reason="대조함")
        else:
            v = O.Recheck(justified=self.justified, reason="원래 답이 결과 표와 맞다")
        return SimpleNamespace(output_parsed=v, usage=self._u(), model=kw["model"])

    def _create(self, **kw):
        self.calls.append(("create", None, kw))
        return SimpleNamespace(output_text=self.guessed, usage=self._u(), model=kw["model"])

    def _embed(self, model, input):
        self.calls.append(("embed", model, input))
        vec = lambda t: [1.0, 0.0] if "매출" in t else [0.0, 1.0]
        return SimpleNamespace(data=[SimpleNamespace(embedding=vec(t)) for t in input],
                               usage=SimpleNamespace(prompt_tokens=40))


def scorer(fake, limit=1.0):
    return O.LlmScorer(fake, "gpt-4.1-mini", "gpt-4.1-mini", "text-embedding-3-small",
                       UsageBudget(limit, load_settings({}).prices))


def test_llm_scorer_reuses_judge_without_gold_and_measures_relevancy():
    fake = FakeLlm(supported=(True, False))
    row = O.evaluate_case(case(), scorer(fake))
    assert row["groundedness"] == 0.5 and row["relevancy"] == 1.0
    assert row["detail"]["relevancy"]["guessed_question"] == "점포별 매출 1위는 어디인가?"
    judge_kw = next(kw for kind, fmt, kw in fake.calls if fmt == "AnswerVerdict")
    content = judge_kw["input"][0]["content"]
    assert "<정답>\n(없음)" in content and "1523400000" in content and "lab.v_payments" in content
    assert [k for k, _, _ in fake.calls] == ["parse", "create", "embed"]
    assert row["cost_usd"] > 0


def test_llm_recheck_only_for_silent_behaviors():
    fake = FakeLlm(justified=False)
    c = case(answer="답변을 실행 결과와 대조하지 못했습니다.", raw_answer="더현대 서울 매출이 1,523,400,000원입니다.")
    row = O.evaluate_case(c, scorer(fake))
    assert row["recheck"] == {"verdict": "unjustified", "reason": "원래 답이 결과 표와 맞다"}
    kw = fake.calls[-1][2]
    assert "<원래 답>\n더현대 서울 매출이 1,523,400,000원입니다." in kw["input"][0]["content"]
    assert [fmt for _, fmt, _ in fake.calls] == ["Recheck"]       # 대체 문구는 근거율·관련성을 재지 않는다


def test_estimate_counts_calls_by_behavior():
    s = load_settings({"OPENAI_API_KEY": "k", "OPENAI_LOWER_MODEL": "gpt-4.1-mini"})
    assert O.estimate([case()], "rules", s) == 0
    answered = O.estimate([case()], "llm", s)
    silent = O.estimate([case(answer="답변을 실행 결과와 대조하지 못했습니다.")], "llm", s)
    asked = O.estimate([case(answer=None, status="needs_input")], "llm", s)
    assert answered > silent > 0 and asked == 0


# --- 원래 답 보존 -------------------------------------------------------------------------------
def test_verify_answer_keeps_raw_answer_once():
    store = MemoryStore()
    s = AgentState.new("점포별 매출 1위는?")
    store.create_session(s, "demo")
    rid = store.save_result(s.id, SALES["sql"], SALES["columns"], SALES["rows"], False)
    s.results = [rid]
    s.stop("완료", 0, "더현대 서울 매출은 9,999,999원입니다.")
    verify_answer(s, store)
    assert any(s.answer.startswith(f) for f in O.FALLBACKS)
    assert s.raw_answer == "더현대 서울 매출은 9,999,999원입니다."
    verify_answer(s, store)              # 화면 조회 때 다시 돌아도 원래 답을 덮지 않는다
    assert s.raw_answer == "더현대 서울 매출은 9,999,999원입니다."


# --- 서비스·API ---------------------------------------------------------------------------------
def app(key=False, client=None, limit=None):
    env = {"OPENAI_API_KEY": "k"} if key else {}
    if limit:
        env["LAB_ONLINE_COST_LIMIT_USD"] = str(limit)
    settings = load_settings(env)
    store, db = MemoryStore(), FakeDb()
    sql = SqlAgentService(store=store, db=db, settings=settings, limits=Limits(per_minute=100))
    online = OnlineEvalService(store=store, settings=settings, client=client)
    return TestClient(create_app(settings=settings, db=db, sql=sql, online=online)), sql, store


def finish(c, q):
    """샘플 시연 세션을 끝까지 돌린다(승인은 모두 허용)."""
    s = c.post("/lab/sql/sessions", json={"question": q, "mode": "demo"}).json()
    for _ in range(6):
        if s["status"] == "running":
            s = c.post(f"/lab/sql/sessions/{s['id']}/step", json={"version": s["version"]}).json()
        elif s["status"] == "needs_approval":
            p = s["pending"][0]
            s = c.post(f"/lab/sql/sessions/{s['id']}/approve",
                       json={"call_id": p["call_id"], "approved": True, "version": s["version"]}).json()
        else:
            break
    return s


def test_api_rules_run_summary_cases_and_golden():
    c, _, store = app()
    done = finish(c, "점포별 매출 합계를 알려줘")
    asked = finish(c, "매출 알려줘")
    assert done["status"] == "done" and asked["status"] == "needs_input"
    plan = c.post("/lab/eval/online/runs", json={"days": 7, "rate": 1.0}).json()
    assert plan["confirm_required"] and plan["eligible"] == 2 and plan["estimate_usd"] == 0
    r = c.post("/lab/eval/online/runs", json={"days": 7, "rate": 1.0, "confirm": True}).json()
    assert r["evaluated"] == 2 and r["cost_usd"] == 0 and r["stopped"] is None
    # 같은 채점 방식으로는 다시 평가하지 않는다
    assert c.post("/lab/eval/online/runs", json={"confirm": True}).json()["evaluated"] == 0
    s = c.get("/lab/eval/online/summary?days=7").json()
    assert s["n"] == 2 and s["behaviors"]["답함"] == 1 and s["behaviors"]["되물음"] == 1
    assert s["groundedness"] == 1.0 and s["daily"][0]["n"] == 2 and set(s["confusion"]) == set(O.SILENT)
    every = c.get("/lab/eval/online/cases?days=7&low=false").json()
    assert every["n"] == 2
    eid = next(x["id"] for x in every["cases"] if x["behavior"] == "답함")
    marked = c.put(f"/lab/eval/online/cases/{eid}/golden", json={"golden": True}).json()
    assert marked["golden_candidate"] is True
    cands = c.get("/lab/eval/online/golden").json()["candidates"]
    assert len(cands) == 1 and cands[0]["cell"] == "online" and cands[0]["status"] == "review"
    assert "lab.v_payments" in cands[0]["task"]["gold_sql"] and cands[0]["task"]["provenance"]["gold_sql_is_draft"]
    assert c.put("/lab/eval/online/cases/nope/golden", json={"golden": True}).status_code == 404
    # 세션을 지우면 평가도 보이지 않는다
    c.delete(f"/lab/sql/sessions/{done['id']}")
    assert c.get("/lab/eval/online/summary?days=7").json()["n"] == 1


def test_api_rate_zero_rejected_and_llm_needs_key():
    c, _, _ = app()
    assert c.post("/lab/eval/online/runs", json={"rate": 0}).status_code == 400
    r = c.post("/lab/eval/online/runs", json={"scorer": "llm", "confirm": True})
    assert r.status_code == 400 and "API 키" in r.json()["error"]
    assert c.get("/lab/eval/online/summary?scorer=x").status_code == 400


def test_api_llm_run_needs_confirm_and_stops_at_budget():
    fake = FakeLlm(usage=(200_000, 20_000))      # 호출당 약 $0.11(gpt-4.1-mini)
    c, _, _ = app(key=True, client=fake, limit=0.2)
    for q in ("점포별 매출 합계를 알려줘", "점포별 매출 1위를 알려줘", "채널별 매출 합계를 알려줘"):
        finish(c, q)
    plan = c.post("/lab/eval/online/runs", json={"scorer": "llm", "max_n": 1}).json()
    assert plan["confirm_required"] and plan["picked"] == 1 and plan["estimate_usd"] > 0 and fake.calls == []
    r = c.post("/lab/eval/online/runs", json={"scorer": "llm", "confirm": True}).json()
    assert r["stopped"] == "비용 상한에 닿아 멈췄다" and r["evaluated"] < 3
    # 한도 검사는 호출 전에 요청 크기로 한다. 가짜가 보고하는 사용량이 커서 마지막 호출만큼은 넘을 수 있다.
    assert 0 < r["cost_usd"] < 0.2 + 0.2
