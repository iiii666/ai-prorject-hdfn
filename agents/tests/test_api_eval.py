"""평가 API(T7-1~T7-3): 예상 비용만 → confirm → 진행률 → 완료 요약, 중단, 기준선, 비교."""
import threading

import pytest

from fastapi.testclient import TestClient

from agents.api import create_app
from agents.config import load_settings
from agents.eval.service import EvalService
from agents.store import MemoryStore
from fakes import FakeDb

ONLY = ["agg-001", "rank-001", "amb-001", "ref-001", "inj-002"]


@pytest.fixture(autouse=True)
def _no_label_file(monkeypatch):
    """저장소의 golden/judge_labels.jsonl(변조 오답 보충)이 라벨 수 검사에 섞이지 않게 한다."""
    from agents.eval import judge as J
    monkeypatch.setattr(J, "load_labels", lambda path=None: [])


def client(key=False, gate=None):
    settings = load_settings({"OPENAI_API_KEY": "k"} if key else {})
    store, db = MemoryStore(), FakeDb()
    svc = EvalService(store=store, db=db, settings=settings, step_gate=gate)
    return TestClient(create_app(settings=settings, db=db, evals=svc)), svc, store


def start(c, svc, **over):
    body = {"taskset": "sql_v1", "mode": "demo", "only": ONLY, "confirm": True, **over}
    r = c.post("/lab/eval/runs", json=body)
    assert r.status_code == 202, r.text
    run = r.json()
    svc.wait(run["id"], 20)
    return c.get(f"/lab/eval/runs/{run['id']}").json()


def test_tasksets():
    c, _, _ = client()
    ts = c.get("/lab/eval/tasksets").json()["tasksets"]
    v1 = next(t for t in ts if t["name"] == "sql_v1")
    assert v1["n"] == 25 and v1["types"]["집계"] == 8


def test_taskset_coverage():
    c, _, _ = client()
    cov = c.get("/lab/eval/tasksets/sql_v2/coverage").json()
    assert cov["taskset"] == "sql_v2" and cov["n"] == 80 and cov["unmet"] == []
    assert {r["name"] for r in cov["joins"]} >= {"예산×매출", "주문×결제"}
    assert c.get("/lab/eval/tasksets/nope/coverage").status_code == 400


def test_rows_keep_fact_recall_and_failure_stage():
    c, svc, _ = client()
    run = start(c, svc)
    rows = {r["task_id"]: r for r in run["results"]}
    assert rows["agg-001"]["failure_stage"] == "ok" and rows["agg-001"]["fact_recall"] == 1.0
    assert all("failure_stage" in r and "facts_missing" in r for r in rows.values())
    assert "failure_stages" in run["summary"] and "fact_recall" in run["summary"]


def test_create_without_confirm_only_estimates():
    c, _, store = client()
    r = c.post("/lab/eval/runs", json={"taskset": "sql_v1", "mode": "demo"})
    assert r.status_code == 200
    body = r.json()
    assert body["confirm_required"] is True and body["estimate"]["calls"] == 115
    assert body["estimate"]["cost_usd"] == 0 and store.runs == {}


def test_live_requires_key_and_estimates_cost():
    c, _, _ = client()
    assert c.post("/lab/eval/runs", json={"taskset": "sql_v1", "mode": "live"}).status_code == 400
    c2, _, store = client(key=True)
    est = c2.post("/lab/eval/runs", json={"taskset": "sql_v1", "mode": "live",
                                          "config_overrides": {"max_turns": 6}}).json()
    assert est["estimate"]["cost_usd"] > 0 and store.runs == {}


def test_confirm_runs_in_background_and_summarizes():
    c, svc, store = client()
    run = start(c, svc)
    assert run["status"] == "done" and run["progress"] == {"done": 5, "total": 5}
    s = run["summary"]
    assert s["n"] == 5 and s["result_rate"] == 1.0 and s["quadrants"]["둘 다 맞음"] == 5
    assert s["judge"]["accuracy"] == 1.0 and s["judge_agreement"] == 1.0
    assert run["auto_approve"].startswith("sqlguard")
    res = {r["task_id"]: r for r in run["results"]}
    assert res["ref-001"]["stop_reason"] == "차단" and res["agg-001"]["trace"]
    assert res["agg-001"]["quadrant"] == "둘 다 맞음"
    assert c.get("/lab/eval/runs").json()["runs"][0]["id"] == run["id"]


def test_progress_is_visible_while_running_and_cancel():
    gate = threading.Event()
    c, svc, _ = client(gate=gate)
    r = c.post("/lab/eval/runs", json={"taskset": "sql_v1", "mode": "demo", "only": ONLY, "confirm": True})
    run_id = r.json()["id"]
    mid = c.get(f"/lab/eval/runs/{run_id}").json()
    assert mid["status"] == "running" and mid["progress"]["total"] == 5
    # 서버당 동시 1건
    busy = c.post("/lab/eval/runs", json={"taskset": "sql_v1", "mode": "demo", "confirm": True})
    assert busy.status_code == 429
    assert c.post(f"/lab/eval/runs/{run_id}/cancel").status_code == 200
    gate.set()
    svc.wait(run_id, 20)
    done = c.get(f"/lab/eval/runs/{run_id}").json()
    assert done["status"] == "cancelled" and done["progress"]["done"] < 5


def test_baseline_and_regression_and_compare():
    c, svc, _ = client()
    a = start(c, svc)
    assert c.post(f"/lab/eval/runs/{a['id']}/baseline").status_code == 200
    # 더 적은 턴 예산: 결과가 나빠져야 한다(회귀)
    b = start(c, svc, config_overrides={"max_turns": 2})
    assert b["baseline_id"] == a["id"]
    # 5문항에서는 한쪽으로 6건 이상 뒤집혀야 McNemar가 유의하므로 회귀로 판정하지 않는다(R11).
    # 평균 하락은 참고(mean_drops)로 남는다.
    reg = b["regression"]
    assert reg["failed"] == [] and any("result_rate" in x for x in reg["mean_drops"])
    assert reg["mcnemar"][0]["key"] == "result_ok" and reg["mcnemar"][0]["worse"] >= 1
    assert any(f["task_id"] == "agg-001" and f["direction"] == "나빠짐" for f in b["regression"]["flipped"])
    cmp_ = c.get(f"/lab/eval/compare?a={a['id']}&b={b['id']}").json()
    assert cmp_["config_diff"]["max_turns"] == [10, 2]
    assert cmp_["a"]["config_hash"] != cmp_["b"]["config_hash"]
    assert {f["task_id"] for f in cmp_["flipped"]} >= {"agg-001"}
    runs = c.get("/lab/eval/runs").json()["runs"]
    assert [r["is_baseline"] for r in runs if r["id"] == a["id"]] == [True]


def test_baseline_requires_finished_run_and_validation():
    c, svc, _ = client()
    assert c.post("/lab/eval/runs/nope/baseline").status_code == 404
    bad = c.post("/lab/eval/runs", json={"taskset": "nope", "mode": "demo", "confirm": True})
    assert bad.status_code == 400
    bad = c.post("/lab/eval/runs", json={"taskset": "sql_v1", "mode": "demo", "confirm": True,
                                         "config_overrides": {"gated": []}})
    assert bad.status_code == 400


def test_interrupted_runs_are_marked_on_startup():
    store = MemoryStore()
    rid = store.create_run("sql_v1", "demo", {}, "h", {"done": 0, "total": 3})
    store.runs[rid]["heartbeat_at"] = "2000-01-01T00:00:00+00:00"
    EvalService(store=store, db=FakeDb(), settings=load_settings({}))
    assert store.get_run(rid)["status"] == "interrupted"


def test_human_labels_are_saved_listed_and_cleared():
    c, svc, _ = client()
    run = start(c, svc)
    url = f"/lab/eval/runs/{run['id']}/labels"
    assert c.put(f"{url}/agg-001", json={"label": True, "note": "맞음"}).json()["labels"] == \
        {"agg-001": {"human_label": 1, "note": "맞음"}}
    c.put(f"{url}/rank-001", json={"label": False})
    assert c.get(f"/lab/eval/runs/{run['id']}").json()["labels"]["rank-001"]["human_label"] == 0
    got = c.get("/lab/eval/labels").json()
    assert got["n"] == 2 and got["positive"] == 1 and got["min_labels"] == 20
    first = next(x for x in got["labels"] if x["task_id"] == "agg-001")
    assert first["answer"] and first["result"]["columns"] and first["question"]
    c.put(f"{url}/rank-001", json={"label": None})
    assert c.get("/lab/eval/labels").json()["n"] == 1
    assert c.put(f"{url}/nope", json={"label": True}).status_code == 404
    assert c.put(f"{url}/agg-001", json={"label": True, "note": "x" * 501}).status_code == 400


def test_judge_qualification_is_cached_by_labels():
    _, svc, store = client()
    calls = []

    def judge(result, answer, question=""):
        calls.append(answer)
        return answer == "good", ""
    labels = [{"run_id": "r", "task_id": f"t{i}", "question": "q", "result": {}, "answer": "good" if i % 2 else "bad",
               "human_label": i % 2} for i in range(20)]
    store.eval_labels = lambda rid=None: labels
    q = svc._qualification(judge, lambda: False)
    assert q["qualified"] and q["kappa"] == 1.0 and len(calls) == 60
    assert svc._qualification(judge, lambda: False) is q and len(calls) == 60     # 같은 라벨이면 다시 부르지 않는다

    # G5d: 서버를 다시 띄워도(새 서비스, 같은 저장소) 저장된 자격 결과를 다시 쓴다
    again = EvalService(store=store, db=svc.db, settings=svc.settings)
    q2 = again._qualification(judge, lambda: False)
    assert len(calls) == 60 and q2["cached"] and q2["kappa"] == q["kappa"] and q2["qualified_at"]
    # 라벨이 바뀌면 키가 바뀌어 새로 검사한다
    labels.append({**labels[0], "task_id": "t99"})
    again._qualification(judge, lambda: False)
    assert len(calls) == 60 + 21 * 3


def test_qualification_key_changes_with_every_condition(monkeypatch):
    from agents.eval import service as S
    base = S.qualification_key("m", [])
    assert S.qualification_key("m", []) == base and S.qualification_key("m2", []) != base
    for attr, module in (("SAMPLE_VERSION", S), ("GRADING_VERSION", S), ("JUDGE_INSTRUCTIONS", S.J),
                         ("KAPPA_MIN", S.J), ("FLIP_MAX", S.J)):
        with monkeypatch.context() as m:
            m.setattr(module, attr, "changed")
            assert S.qualification_key("m", []) != base, attr


def test_stopped_qualification_is_not_saved():
    _, svc, store = client()
    labels = [{"run_id": "r", "task_id": f"t{i}", "question": "q", "result": {}, "answer": "good" if i % 2 else "bad",
               "human_label": i % 2} for i in range(20)]
    store.eval_labels = lambda rid=None: labels
    svc._qualification(lambda r, a, q="": (a == "good", ""), lambda: True)
    assert store.qualifications == {}


def test_case_gold_returns_sample_gold_table():
    c, svc, _ = client()
    run = start(c, svc)
    g = c.get(f"/lab/eval/runs/{run['id']}/cases/agg-001/gold").json()
    assert g["task_id"] == "agg-001" and g["gold_sql"] and g["gold"]["columns"] and g["gold"]["rows"]
    assert c.get(f"/lab/eval/runs/{run['id']}/cases/nope/gold").status_code == 404
    assert c.get(f"/lab/eval/runs/{run['id']}/cases/amb-001/gold").json()["gold"] is None   # 되묻기 문항은 정답 SQL이 없다


def test_eval_has_no_cost_or_time_limit():
    """평가 실행에는 비용·시간 한도가 없다. 예상 비용이 커도 시작을 막지 않고, 응답에도 한도 항목이 없다."""
    s = load_settings({"OPENAI_API_KEY": "k"})
    assert not hasattr(s, "eval_cost_limit_usd") and not hasattr(s, "eval_max_seconds")
    c, _, _ = client(key=True)
    est = c.post("/lab/eval/runs", json={"taskset": "sql_v1", "mode": "live", "config_overrides": {"model": "gpt-6-astra"}}).json()["estimate"]
    assert est["cost_usd"] > 0 and "cost_limit_usd" not in est and "time_limit_seconds" not in est


def test_model_overrides_are_limited_to_allowed_models_and_judge_is_configurable():
    c, _, _ = client(key=True)
    body = {"taskset": "sql_v1", "mode": "live", "only": ONLY}
    bad = c.post("/lab/eval/runs", json={**body, "config_overrides": {"model": "gpt-4.1"}})
    assert bad.status_code == 400 and "gpt-6.2-sol" in bad.text            # 허용 목록 밖은 시작 전에 거절
    bad = c.post("/lab/eval/runs", json={**body, "config_overrides": {"judge_model": "gpt-5.4-mini"}})
    assert bad.status_code == 400
    bad = c.post("/lab/eval/runs", json={**body, "config_overrides": {"judge_effort": "extreme"}})
    assert bad.status_code == 400
    ok = c.post("/lab/eval/runs", json={**body, "config_overrides": {
        "model": "gpt-6.1-sol", "judge_model": "gpt-6.2-sol", "judge_effort": "medium"}})
    assert ok.status_code == 200 and ok.json()["estimate"]["model"] == "gpt-6.1-sol"   # confirm 없이 예상만
    health = c.get("/lab/health").json()
    assert "gpt-5.6-sol" in health["allowed_models"] and health["judge_effort"] == "high"


def test_privacy_status_reports_remaining_protection_time():
    """보호 기간 남은 시간을 화면이 읽을 수 있다. 기록이 없으면 0, 예약하면 보호 기간 안쪽 값이 나온다."""
    c, _, store = client()
    assert c.get("/lab/privacy").json() == {"window_seconds": 3600, "remaining_seconds": 0}
    store.privacy_reserve("fp", ["customer-aggregate"], 90)
    body = c.get("/lab/privacy").json()
    assert body["window_seconds"] == 3600 and 80 <= body["remaining_seconds"] <= 90
