"""평가 서비스: 예상 비용 안내 → 확인 → 백그라운드 실행(서버당 1건, 중단 가능) → 저장 → 기준선·비교(PLAN §5.4~5.5)."""
import threading
from collections import Counter

from ..config import Settings
from ..sql_agent import BadRequest, TooMany
from ..store import NotFound
from . import judge as J
from .regress import check, config_diff, flipped
from .runner import estimate, evaluate, list_tasksets, load_taskset, make_config, config_hash

AUTO_APPROVE = "sqlguard 통과 읽기 쿼리만 자동 승인(D7) — 사람 승인 단계를 대신한다"


class EvalService:
    def __init__(self, store, db, settings: Settings, step_gate: threading.Event | None = None, client=None):
        self.store, self.db, self.settings = store, db, settings
        self.lock, self.threads, self.stops = threading.Lock(), {}, {}
        self.step_gate = step_gate      # 테스트용: 첫 문항 뒤에서 멈춰 진행 중 상태를 보게 한다
        self._client = client
        self.store.mark_interrupted_runs()

    # --- 목록 ---------------------------------------------------------------------------
    def tasksets(self):
        out = []
        for name in list_tasksets():
            tasks = load_taskset(name)
            out.append({"name": name, "n": len(tasks), "types": dict(Counter(t["type"] for t in tasks))})
        return out

    # --- 실행 ---------------------------------------------------------------------------
    def create(self, taskset, mode="demo", overrides=None, confirm=False, only=None):
        try:
            tasks = load_taskset(taskset)
            cfg = make_config(overrides)
        except ValueError as e:
            raise BadRequest(str(e))
        if mode not in ("demo", "live"):
            raise BadRequest("mode는 demo 또는 live다.")
        if mode == "live" and not self.settings.has_key:
            raise BadRequest("OpenAI API 키가 없어 실제 AI 평가를 할 수 없다. 샘플 시연 모드를 사용한다.")
        if only:
            tasks = [t for t in tasks if t["id"] in set(only)]
            if not tasks:
                raise BadRequest("only에 해당하는 문항이 없다.")
        est = estimate(tasks, mode, cfg, self.settings.prices)
        if not confirm:
            return {"confirm_required": True, "estimate": est, "taskset": taskset, "mode": mode,
                    "config_hash": config_hash(cfg, mode)}
        with self.lock:
            if any(t.is_alive() for t in self.threads.values()):
                raise TooMany("평가는 서버당 한 번에 1건만 실행한다. 진행 중인 실행이 끝난 뒤 다시 시도한다.")
            run_id = self.store.create_run(taskset, mode, {k: cfg[k] for k in ("instructions", "model", "effort",
                                           "max_turns")}, config_hash(cfg, mode), {"done": 0, "total": len(tasks)})
            stop = threading.Event()
            th = threading.Thread(target=self._work, args=(run_id, tasks, mode, overrides or {}, stop), daemon=True)
            self.threads[run_id], self.stops[run_id] = th, stop
            th.start()
        return {**self.view(run_id), "estimate": est}

    def _judge(self, mode):
        if mode == "live":
            from openai import OpenAI
            return J.llm_judge(self._client or OpenAI(), self.settings.lower_model)
        return J.rule_judge

    def _work(self, run_id, tasks, mode, overrides, stop):
        cost = [0.0]

        def on_result(i, n, row):
            self.store.add_eval_result(run_id, row)
            cost[0] += row["cost_usd"]
            self.store.update_run(run_id, progress={"done": i, "total": n}, cost_usd=cost[0])
            if self.step_gate is not None:
                self.step_gate.wait(20)

        try:
            judge = self._judge(mode)
            result = evaluate(tasks, self.db, mode, overrides, prices=self.settings.prices, client=self._client,
                              judge=judge, on_result=on_result, should_stop=stop.is_set)
            summary = result["summary"]
            validation = J.validate(judge)
            summary["judge"] = {k: validation[k] for k in ("accuracy", "distribution", "labels")}
            judged = [r for r in result["rows"] if r.get("judge_ok") is not None]
            summary["judge_agreement"] = (sum(r["judge_ok"] == r["result_ok"] for r in judged) / len(judged)
                                          if judged else None)
            self.store.update_run(run_id, status="cancelled" if stop.is_set() else "done", summary=summary,
                                  cost_usd=summary.get("cost_usd", cost[0]), finished=True)
        except Exception as e:  # 실패도 기록해 화면이 원인을 보여 줄 수 있게 한다
            self.store.update_run(run_id, status="failed", error=f"{type(e).__name__}: {e}"[:500], finished=True)

    def cancel(self, run_id):
        run = self.store.get_run(run_id)
        if run["status"] != "running":
            raise BadRequest("진행 중인 실행이 아니다.")
        if run_id in self.stops:
            self.stops[run_id].set()
        else:
            self.store.update_run(run_id, status="cancelled", finished=True)
        return self.view(run_id)

    def wait(self, run_id, timeout=None):
        th = self.threads.get(run_id)
        if th:
            th.join(timeout)

    # --- 기준선·비교 ------------------------------------------------------------------------
    def set_baseline(self, run_id):
        run = self.store.get_run(run_id)
        if run["status"] != "done":
            raise BadRequest("끝난 실행만 기준선으로 지정할 수 있다.")
        self.store.set_baseline(run_id, run["taskset"], run["mode"])
        return self.view(run_id)

    def view(self, run_id):
        run = self.store.get_run(run_id)
        results = self.store.eval_results(run_id)
        base = self.store.baseline_run(run["taskset"], run["mode"])
        regression = None
        if base and base["id"] != run_id and run.get("summary") and base.get("summary"):
            regression = {"failed": check(run["summary"], base["summary"]),
                          "flipped": flipped(self.store.eval_results(base["id"]), results),
                          "config_diff": config_diff(base["config"], run["config"])}
        return {**run, "results": results, "baseline_id": base["id"] if base else None,
                "regression": regression, "auto_approve": AUTO_APPROVE}

    def compare(self, a, b):
        ra, rb = self.store.get_run(a), self.store.get_run(b)
        return {"a": ra, "b": rb, "config_diff": config_diff(ra["config"], rb["config"]),
                "flipped": flipped(self.store.eval_results(a), self.store.eval_results(b)),
                "regression": check(rb.get("summary") or {}, ra.get("summary") or {})}

    def runs(self):
        return self.store.list_runs()


__all__ = ["EvalService", "NotFound"]
