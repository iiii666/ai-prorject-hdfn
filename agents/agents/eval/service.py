"""평가 서비스: 예상 비용 안내 → 확인 → 백그라운드 실행(서버당 1건, 중단 가능) → 저장 → 기준선·비교(PLAN §5.4~5.5)."""
import hashlib
import json
import threading
import uuid
import time
from collections import Counter

from ..config import Settings
from ..auth import current_principal, set_principal, reset_principal
from ..harness.budget import UsageBudget
from ..sql_agent import BadRequest, TooMany, Forbidden
from ..store import NotFound
from . import judge as J
from .sample import SAMPLE_VERSION
from .regress import config_diff, flipped, regression
from .runner import (GRADING_VERSION, estimate, evaluate, label_contexts, list_tasksets, load_taskset, make_config,
                     config_hash, selection_key)

AUTO_APPROVE = "sqlguard 통과 읽기 쿼리만 자동 승인(D7) — 사람 승인 단계를 대신한다"


def qualification_key(judge_model, labels):
    """판정자 자격 결과를 다시 써도 되는 조건. 판정자 모델·지시문·라벨, 정답 표를 만드는 평가 샘플과
    채점 기준(기대 사실), 자격 기준값 중 하나라도 바뀌면 키가 바뀌어 새로 검사한다."""
    parts = {"judge_model": judge_model,
             "instructions": hashlib.sha256(J.JUDGE_INSTRUCTIONS.encode()).hexdigest(),
             "labels": J.labels_hash(labels), "dataset": SAMPLE_VERSION, "grading": GRADING_VERSION,
             "kappa_min": J.KAPPA_MIN, "flip_max": J.FLIP_MAX}
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


class EvalService:
    def __init__(self, store, db, settings: Settings, step_gate: threading.Event | None = None, client=None):
        self.store, self.db, self.settings = store, db, settings
        self.lock, self.threads, self.stops = threading.Lock(), {}, {}
        self.step_gate = step_gate      # 테스트용: 첫 문항 뒤에서 멈춰 진행 중 상태를 보게 한다
        self._client = client
        self._quals = {}   # qualification_key -> 자격 결과(§5.2 캐시, 원본은 store의 lab_eval_qualifications)
        self.worker_id = str(uuid.uuid4())
        self.store.mark_interrupted_runs()

    # --- 목록 ---------------------------------------------------------------------------
    def tasksets(self):
        out = []
        for name in list_tasksets():
            tasks = load_taskset(name)
            out.append({"name": name, "n": len(tasks), "types": dict(Counter(t["type"] for t in tasks))})
        return out

    def coverage(self, name):
        """태스크셋의 커버리지 표(뷰·조인 조합·리니지 도메인, 설계 §3 ①). DB가 필요 없다."""
        from .golden.stats import coverage
        try:
            tasks = load_taskset(name)
        except ValueError as e:
            raise BadRequest(str(e))
        return {"taskset": name, **coverage(tasks)}

    # --- 실행 ---------------------------------------------------------------------------
    def create(self, taskset, mode="demo", overrides=None, confirm=False, only=None):
        if current_principal().role != "admin" and (overrides or {}).get("instructions"):
            raise Forbidden("지시문 변경은 관리자만 할 수 있다.")
        try:
            tasks = load_taskset(taskset)
            cfg = make_config(overrides, self.settings.lower_model)
            cfg["privacy_window_seconds"] = self.settings.privacy_window_seconds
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
        key = selection_key(tasks, mode, cfg)
        try:
            est = estimate(tasks, mode, cfg, self.settings.prices)
        except ValueError as e:
            raise BadRequest(str(e)) from None
        est["cost_limit_usd"] = self.settings.eval_cost_limit_usd
        if not confirm:
            return {"confirm_required": True, "estimate": est, "taskset": taskset, "mode": mode,
                    "config_hash": config_hash(cfg, mode)}
        if mode == "live" and est["cost_usd"] > self.settings.eval_cost_limit_usd:
            raise BadRequest("예상 비용이 평가 전체 비용 한도를 넘는다. 문항을 줄이거나 한도를 확인한다.")
        with self.lock:
            if any(t.is_alive() for t in self.threads.values()):
                raise TooMany("평가는 서버당 한 번에 1건만 실행한다. 진행 중인 실행이 끝난 뒤 다시 시도한다.")
            saved_config = {k: cfg[k] for k in ("instructions", "model", "effort", "max_turns", "judge_model",
                            "judge_instructions_hash", "grading_version", "dataset", "eval_metadata")}
            saved_config.update(selection_key=key, case_ids=sorted(t["id"] for t in tasks))
            run_id = self.store.create_run(taskset, mode, saved_config, config_hash(cfg, mode),
                                           {"done": 0, "total": len(tasks)}, worker_id=self.worker_id)
            stop = threading.Event()
            th = threading.Thread(target=self._work_as, args=(current_principal(), run_id, tasks, mode,
                                                              overrides or {}, stop), daemon=True)
            self.threads[run_id], self.stops[run_id] = th, stop
            th.start()
        return {**self.view(run_id), "estimate": est}

    def _judge(self, mode, budget):
        if mode == "live":
            from openai import OpenAI
            return J.llm_judge(self._client or OpenAI(max_retries=0), self.settings.lower_model,
                               budget=budget, prices=self.settings.prices)
        return J.rule_judge

    def _work_as(self, principal, run_id, tasks, mode, overrides, stop):
        token = set_principal(principal)
        try:
            self._work(run_id, tasks, mode, overrides, stop)
        finally:
            reset_principal(token)

    def _work(self, run_id, tasks, mode, overrides, stop):
        cost = [0.0]
        budget = UsageBudget(self.settings.eval_cost_limit_usd, self.settings.prices)
        deadline = time.monotonic() + self.settings.eval_max_seconds

        def stopped():
            return stop.is_set() or self.store.is_cancel_requested(run_id) or time.monotonic() >= deadline

        def on_result(i, n, row):
            self.store.add_eval_result(run_id, row)
            cost[0] = budget.used
            self.store.update_run(run_id, progress={"done": i, "total": n}, cost_usd=cost[0])
            if self.step_gate is not None:
                self.step_gate.wait(20)

        try:
            judge = self._judge(mode, budget)
            # live 판정자는 사람 라벨로 자격을 얻어야 결과에 반영된다. demo 규칙 판정기는 결정적이라 늘 반영한다.
            qual = self._qualification(judge, stopped) if mode == "live" else None
            result = evaluate(tasks, self.db, mode, overrides, prices=self.settings.prices, client=self._client,
                              judge=judge, on_result=on_result, should_stop=stopped,
                              judge_model=self.settings.lower_model, fingerprint_key=self.store.evaluation_key(),
                              budget=budget, privacy_window_seconds=self.settings.privacy_window_seconds,
                              judge_qualified=mode != "live" or bool(qual and qual["qualified"]))
            summary = result["summary"]
            summary["judge_qualification"] = qual
            if not stopped() and not summary.get("budget_exhausted"):
                validation = J.validate(judge, should_stop=stopped)
                summary["judge"] = {k: validation[k] for k in ("accuracy", "distribution", "labels")}
            judged = [r for r in result["rows"] if r.get("judge_ok") is not None]
            summary["judge_agreement"] = (sum(r["judge_ok"] == r["sql_ok"] for r in judged) / len(judged)
                                          if judged else None)
            summary["cost_usd"] = round(budget.used, 6)
            if summary.get("n"):
                summary["cost_per_task"] = round(budget.used / summary["n"], 6)
                summary["success_per_usd"] = (round(sum(r["result_ok"] for r in result["rows"]) / budget.used, 2)
                                                if budget.used else None)
            timed_out = time.monotonic() >= deadline
            status = "failed" if timed_out or summary.get("budget_exhausted") else ("cancelled" if stopped() else "done")
            self.store.update_run(run_id, status=status, summary=summary, cost_usd=summary["cost_usd"],
                                  error=("평가 전체 시간 한도를 넘었다" if timed_out else
                                         "평가 비용 한도로 실행이 중단되었다" if summary.get("budget_exhausted") else None),
                                  finished=True)
        except Exception as e:  # 실패도 기록해 화면이 원인을 보여 줄 수 있게 한다
            self.store.update_run(run_id, status="failed", cost_usd=round(budget.used, 6),
                                  error=f"{type(e).__name__}: {e}"[:500], finished=True)

    def _qualification(self, judge, stopped):
        # 화면에서 단 라벨 + 실제 답을 변조해 만든 오답 보충 라벨(golden/judge_labels.jsonl, 설계 §5.1)
        labels = self.store.eval_labels() + J.load_labels()
        key = qualification_key(self.settings.lower_model, labels)
        if key not in self._quals:
            # G5d: 서버를 다시 띄워도 같은 조건의 자격 결과를 다시 쓴다(비용, 실행마다 다른 kappa 방지).
            saved = self.store.get_qualification(key)
            if saved:
                self._quals[key] = {**saved, "cached": True}
        if key not in self._quals:
            from contextlib import nullcontext
            ctx = self.db.evaluation_snapshot() if hasattr(self.db, "evaluation_snapshot") else nullcontext(self.db)
            with ctx as snap:   # 평가 때처럼 정답 표·기대 사실을 판정자에 준다
                contexts = label_contexts(labels, snap, self.store.get_run)
            q = J.qualify(judge, labels, should_stop=stopped, contexts=contexts) | {"judge_model": self.settings.lower_model}
            if stopped():
                return q
            self.store.save_qualification(key, q)
            self._quals[key] = q
        return self._quals[key]

    # --- 사람 판정 라벨(§5.1) ---------------------------------------------------------------
    def set_label(self, run_id, task_id, label, note=""):
        if len(note or "") > 500:
            raise BadRequest("메모는 500자 이하로 쓴다.")
        self.store.set_label(run_id, task_id, label, note)
        return {"labels": self._run_labels(run_id)}

    def _run_labels(self, run_id):
        return {x["task_id"]: {"human_label": x["human_label"], "note": x["note"]}
                for x in self.store.eval_labels(run_id)}

    def labels(self):
        stored, filed = self.store.eval_labels(), J.load_labels()
        items = stored + filed
        pos = sum(x["human_label"] for x in items)
        return {"labels": items, "n": len(items), "positive": pos, "negative": len(items) - pos,
                "from_file": len(filed), "min_labels": J.MIN_LABELS, "labels_hash": J.labels_hash(items)}

    # --- 사례 정답 표(사람 판정용) -------------------------------------------------------------
    def case_gold(self, run_id, task_id):
        """사례의 정답 결과. 평가와 같은 고정 합성 샘플(SampleDatabase)에서 gold_sql을 돌린다.
        운영 DB 값이 아니며, 화면에는 고객 수 5 미만 그룹을 가려서 보낸다(정답은 보호 필터를 거치지 않으므로)."""
        from contextlib import nullcontext
        from ..harness.policy import mask_small_groups
        from .runner import gold_results
        from .sample import SampleDatabase
        run = self.store.get_run(run_id)
        if not any(r["task_id"] == task_id for r in self.store.eval_results(run_id)):
            raise NotFound(task_id)
        task = next((t for t in load_taskset(run["taskset"]) if t["id"] == task_id), None)
        if not task or not task.get("gold_sql"):
            return {"task_id": task_id, "gold": None, "gold_sql": None, "masked": 0}
        ctx = self.db.evaluation_snapshot() if hasattr(self.db, "evaluation_snapshot") else nullcontext(self.db)
        with ctx as snap:
            sample = SampleDatabase(snap, metadata=run["config"].get("eval_metadata", "on") == "on")
            g = gold_results(task, sample, {})[0]
        rows, masked = mask_small_groups([str(c) for c in g["columns"]], g["rows"][:50])
        return {"task_id": task_id, "gold_sql": task["gold_sql"], "masked": masked,
                "gold": {"columns": g["columns"], "rows": rows, "truncated": g["truncated"] or len(g["rows"]) > 50}}

    def cancel(self, run_id):
        run = self.store.get_run(run_id)
        if run["status"] != "running":
            raise BadRequest("진행 중인 실행이 아니다.")
        self.store.request_cancel(run_id)
        if run_id in self.stops:
            self.stops[run_id].set()
        return self.view(run_id)

    def wait(self, run_id, timeout=None):
        th = self.threads.get(run_id)
        if th:
            th.join(timeout)

    # --- 기준선·비교 ------------------------------------------------------------------------
    def set_baseline(self, run_id):
        if current_principal().role != "admin":
            raise Forbidden("기준선 변경은 관리자만 할 수 있다.")
        run = self.store.get_run(run_id)
        if run["status"] != "done":
            raise BadRequest("끝난 실행만 기준선으로 지정할 수 있다.")
        key = run["config"].get("selection_key")
        if not key or not (run.get("summary") or {}).get("gold_hash"):
            raise BadRequest("이전 평가에는 비교 근거가 없다. 다시 평가한 뒤 기준선으로 지정한다.")
        self.store.set_baseline(run_id, run["taskset"], run["mode"], key)
        return self.view(run_id)

    def view(self, run_id):
        self.store.mark_interrupted_runs()
        run = self.store.get_run(run_id)
        results = self.store.eval_results(run_id)
        key = run["config"].get("selection_key")
        base = self.store.baseline_run(run["taskset"], run["mode"], key) if key else None
        reg = None
        warning = None
        if base and base["id"] != run_id and run.get("summary") and base.get("summary"):
            if run["summary"].get("gold_hash") != base["summary"].get("gold_hash"):
                warning = "평가 데이터가 달라 기준선과 비교할 수 없습니다."
            else:
                base_rows = self.store.eval_results(base["id"])
                reg = {**regression(run["summary"], base["summary"], base_rows, results),
                              "flipped": flipped(base_rows, results),
                              "config_diff": config_diff(base["config"], run["config"])}
        return {**run, "results": results, "labels": self._run_labels(run_id), "baseline_id": base["id"] if base else None,
                "regression": reg, "comparison_warning": warning, "auto_approve": AUTO_APPROVE}

    def compare(self, a, b):
        ra, rb = self.store.get_run(a), self.store.get_run(b)
        sa, sb = ra.get("summary") or {}, rb.get("summary") or {}
        if (ra["status"] != "done" or rb["status"] != "done" or ra["taskset"] != rb["taskset"]
                or ra["mode"] != rb["mode"] or not ra["config"].get("selection_key")
                or ra["config"].get("selection_key") != rb["config"].get("selection_key")
                or not sa.get("gold_hash") or sa.get("gold_hash") != sb.get("gold_hash")):
            raise BadRequest("평가 문항·판정 기준 또는 데이터가 달라 비교할 수 없다.")
        rows_a, rows_b = self.store.eval_results(a), self.store.eval_results(b)
        reg = regression(sb, sa, rows_a, rows_b)
        return {"a": ra, "b": rb, "config_diff": config_diff(ra["config"], rb["config"]),
                "flipped": flipped(rows_a, rows_b), "regression": reg["failed"], "mcnemar": reg["mcnemar"],
                "notes": reg["notes"]}

    def runs(self):
        self.store.mark_interrupted_runs()
        return self.store.list_runs()


__all__ = ["EvalService", "NotFound"]
