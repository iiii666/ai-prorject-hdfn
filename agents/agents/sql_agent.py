"""SQL 에이전트 세션 서비스: create / step / approve / answer (PLAN §4.3, §4.6).

게이트에 걸리면 루프를 멈추고 입력 배열을 저장한다. 승인·답변이 오면 function_call_output을 붙여 이어간다
(bardroh day10/17 패턴). 세션은 저장소에 있으므로 서버가 재시작되어도 이어갈 수 있다.
"""
import json
import threading
import time
from collections import deque

from .config import Settings, price
from .harness.core import CONFIG, Runtime, run
from .harness.fake_model import DemoModel, FakeClient
from .harness.policy import input_gate, output_gate, numbers_in, grade_of
from .harness.session import AgentState
from .sqlguard import check
from .privacy import protect
from .store import Conflict
from .tools.sql_tools import TOOLS, SqlTools
from .intent import check_intent, answers_from_events

REJECTED = ("사용자가 실행을 거절했다. 같은 SQL을 다시 실행하지 말고, 조건을 좁히는 등 다른 방법을 제안하거나 "
            "ask_user로 무엇을 바꿀지 묻는다.")


class BadRequest(Exception):
    pass


class TooMany(Exception):
    pass


class Forbidden(Exception):
    pass


class Limits:
    """서버당 동시 실행 한도와 분당 실행 한도(T4-5)."""

    def __init__(self, concurrent=2, per_minute=12):
        self.sem, self.per_minute = threading.BoundedSemaphore(concurrent), per_minute
        self.recent, self.lock = deque(), threading.Lock()

    def acquire(self):
        with self.lock:
            now = time.monotonic()
            while self.recent and now - self.recent[0] > 60:
                self.recent.popleft()
            if len(self.recent) >= self.per_minute:
                return f"분당 실행 한도({self.per_minute}건)를 넘었다. 잠시 뒤 다시 시도한다."
            if not self.sem.acquire(blocking=False):
                return "동시 실행 한도를 넘었다. 다른 실행이 끝난 뒤 다시 시도한다."
            self.recent.append(now)
            return None

    def release(self):
        self.sem.release()


def held_numbers(s: AgentState) -> list[str]:
    """출력 게이트: 최종 답의 숫자 중 도구 결과(근거)에 없던 것."""
    if s.stop_reason != "완료":
        return []
    seen, count = set(), 0
    calls = {m["call_id"]: m.get("name") for m in s.messages if m.get("type") == "function_call"}
    for m in reversed(s.messages):
        if m.get("type") == "function_call_output" and calls.get(m["call_id"]) == "run_sql" \
                and not m["output"].startswith("error"):
            try:
                payload = json.loads(_strip(m["output"]))
                count = int(payload.get("row_count", 0) or 0)
                seen = numbers_in(json.dumps({"rows": payload.get("rows", []),
                                              "row_count": count}, ensure_ascii=False))
            except (TypeError, ValueError):
                seen, count = set(), 0
            break
    return output_gate(s.answer or "", seen, s.question, row_count=count)


def _strip(out: str) -> str:
    if out.startswith("<데이터>"):
        out = out[len("<데이터>\n"): out.rfind("\n</데이터>")]
    return out


def privacy_filtered(result):
    """고객 보호 기준이 결과를 가렸을 수 있으면 True. 0행인데 원본도 비었다고 확인되면 False다."""
    return protect(result["sql"]).applied and (result.get("metadata") or {}).get("privacy_masked") is not False


def result_meets_policy(result):
    """Old saved results may predate the current SQL and privacy checks."""
    g = check(result.get("sql", ""))
    if not g.ok:
        return False
    privacy = protect(g.sql)
    return privacy.ok and not privacy.changed


def verify_answer(s, store):
    """Apply the same conservative answer gate in interactive and eval runs.

    게이트가 답을 바꾸면 바꾸기 전 답을 raw_answer에 한 번만 남긴다(운영 평가가 대체가 지나쳤는지 본다)."""
    before = s.answer
    _verify_answer(s, store)
    if before and s.answer != before and s.raw_answer is None:
        s.raw_answer = before


BUDGET_STOPS = ("반복 예산", "토큰 예산", "시간 예산", "비용 예산")


def _explain_budget_stop(s):
    """예산을 다 쓰고 답 없이 멈췄을 때, 사용자에게 이유를 알려 주는 안내 답변을 만든다."""
    blocks = [e for e in s.events if e.get("tool") == "sqlguard" and e.get("reason")]
    if blocks:
        last = blocks[-1]["reason"]
        s.answer_warning = f"SQL이 {len(blocks)}번 차단되어 답을 만들지 못했다. 마지막 사유: {last}"
        s.answer = ("여러 번 조회를 시도했지만 개인정보 보호 규칙 등으로 SQL이 차단되어 답을 만들지 못했습니다. "
                    f"마지막 차단 사유: {last}. 질문을 더 단순하게 나누거나(예: 건수와 비율을 따로) "
                    "집계 기준을 구체적으로 적어 다시 질문해 주세요.")
    else:
        s.answer_warning = f"{s.stop_reason}에 도달해 답을 만들지 못했다"
        s.answer = (f"{s.stop_reason}을(를) 모두 사용해 답을 만들지 못했습니다. "
                    "질문을 더 구체적으로 나누어 다시 질문해 주세요.")


def _verify_answer(s, store):
    s.held = held_numbers(s)
    if s.stop_reason in BUDGET_STOPS and not s.answer:
        _explain_budget_stop(s)
        return
    if s.stop_reason != "완료" or not s.answer:
        return
    from .eval.judge import rule_judge
    if s.results:
        r = store.get_result(s.results[-1])
        intent = check_intent(s.question, r["sql"], answers_from_events(s.events))
        if intent["status"] == "review":
            s.held = []
            s.answer_warning = " ".join(c["reason"] for c in intent["checks"] if c["status"] == "review")
            s.answer = "질문의 조건과 조회 결과가 일치하는지 확인하지 못했습니다. 조건을 확인하고 다시 질문해 주세요."
            return
        if protect(r["sql"]).applied and not r["rows"]:
            # G5b: 원본도 비었으면 보호 문구를 붙이지 않는다. 확인하지 못했으면 예전처럼 두 경우를 함께 말한다.
            s.held = []
            masked = (r.get("metadata") or {}).get("privacy_masked")
            if masked is False:
                s.answer = "조건에 맞는 데이터가 없습니다."
            elif masked:
                s.answer_warning = "조건에 맞는 그룹이 모두 고객 5명 미만이라 값을 공개하지 않았다."
                s.answer = "조건에 맞는 데이터가 공개 기준 고객 수에 미달해 공개할 수 없습니다."
            else:
                s.answer_warning = "고객 보호 기준이 적용되어 원본 데이터가 없는지 확인할 수 없습니다."
                s.answer = "조건에 맞는 데이터가 없거나 공개할 수 있는 고객 수에 미달했습니다."
            return
        if not r["rows"]:
            # G5d nod-002: 0행인데 모델이 기간·조건을 풀어 쓴 답은 게이트에 걸려 대체 문구가 됐다. 0행은 데이터 없음이다.
            s.held = []
            s.answer = "조건에 맞는 데이터가 없습니다."
            return
        seen = numbers_in(json.dumps({"rows": r["rows"], "row_count": len(r["rows"])}, ensure_ascii=False))
        s.held = output_gate(s.answer, seen, s.question, row_count=len(r["rows"]))
        consistent, reason = rule_judge(r, s.answer, s.question)
        if not consistent or s.held:
            s.answer_warning = reason if not consistent else "실행 결과에 없는 숫자가 있다"
            s.answer = "답변을 실행 결과와 대조하지 못했습니다. 아래 결과 표를 확인하세요."
    elif any(e.get("via") == "privacy" for e in s.events):
        event = next(e for e in reversed(s.events) if e.get("via") == "privacy")
        s.answer_warning = event.get("reason") or "고객 집계 보호 정책으로 조회가 제한되었다"
        s.answer = "고객 집계 보호 정책으로 조회할 수 없습니다. 보호 기간이 지난 뒤 다시 시도해 주세요."
    elif not any(word in s.answer for word in ("거절", "할 수 없", "수 없습니다", "조회하지 않", "처리하지 않", "불가")):
        s.answer_warning = "조회 결과가 없어 답변의 근거를 확인할 수 없다"
        s.answer = "답변을 실행 결과와 대조하지 못했습니다. 다시 질문해 주세요."


class SqlAgentService:
    def __init__(self, store, db, settings: Settings, limits=None, live_client=None, config=None):
        self.store, self.db, self.settings = store, db, settings
        self.limits = limits or Limits(per_minute=settings.steps_per_minute)
        self._live = live_client
        self.config = dict(config) if config is not None else {**CONFIG, "privacy_window_seconds": settings.privacy_window_seconds}

    # --- 구성 ---------------------------------------------------------------------------
    def client(self, mode):
        if mode == "demo":
            return FakeClient(DemoModel()), DemoModel.model
        if not self.settings.has_key:
            raise BadRequest("OpenAI API 키가 없어 실제 AI 모드를 쓸 수 없다. 샘플 시연 모드를 사용한다.")
        try:
            if self.config["model"] == "demo-rules" or price(self.config["model"], self.settings.prices) == (0.0, 0.0):
                raise ValueError("실제 AI 모델에 유효한 단가가 필요하다")
        except ValueError as e:
            raise BadRequest(str(e)) from None
        if self._live is None:
            from openai import OpenAI
            self._live = OpenAI(max_retries=0)
        return self._live, self.config["model"]

    def runtime(self, s: AgentState, mode, approve=lambda n, a: None):
        client, model = self.client(mode)
        tools = SqlTools(self.db, self.store, s.id, self.config, events=s.events,
                         question=s.question, answers=answers_from_events(s.events))
        tools.results = s.results
        rt = Runtime(client=client, tools=TOOLS, impl=tools.impl(), config=self.config, approve=approve,
                     prices=self.settings.prices, model_name=model).bind(s)
        return rt, tools

    # --- 동작 ---------------------------------------------------------------------------
    def create(self, question: str, mode: str = "demo"):
        question = (question or "").strip()
        if not question:
            raise BadRequest("질문을 입력한다.")
        if mode not in ("demo", "live"):
            raise BadRequest("mode는 demo 또는 live다.")
        if mode == "live":
            self.client("live")
        s = AgentState.new(question)
        blocked = input_gate(question)
        if blocked:
            s.events.append({"turn": 0, "tool": "input_gate", "grade": "입력", "approved": False,
                             "args": {}, "reason": blocked})
            s.stop("차단", 0, blocked)
        self.store.create_session(s, mode)
        return self.view(s.id)

    def _load(self, sid, version):
        s, mode, v = self.store.load_session(sid)
        if version is not None and version != v:
            raise Conflict(sid)
        if s.policy_version < 1:
            raise BadRequest("이전 세션에 현재 보호 기준이 적용되지 않았다. 새 질문을 시작한다.")
        for rid in s.results:
            try:
                if not result_meets_policy(self.store.get_result(rid)):
                    raise BadRequest("이전 결과에 현재 보호 기준이 적용되지 않았다. 새 질문을 시작한다.")
            except BadRequest:
                raise
            except Exception:
                raise BadRequest("이전 조회 결과를 확인할 수 없다. 새 질문을 시작한다.") from None
        return s, mode, v

    def step(self, sid, version=None):
        with self.store.session_lock(sid):
            return self._step_locked(sid, version)

    def _step_locked(self, sid, version=None):
        s, mode, v = self._load(sid, version)
        if s.status != "running":
            return self.view(sid)
        why = self.limits.acquire()
        if why:
            raise TooMany(why)
        try:
            rt, tools = self.runtime(s, mode)
            run(rt, s)
            self._after(s, tools)
            self.store.save_trace(s.id, s.trace, s.stop_reason)
            self.store.save_session(s, v)
        finally:
            self.limits.release()
        return self.view(sid)

    def _after(self, s, tools):
        for p in s.pending:
            if p["name"] == "run_sql" and "check" not in p:
                p["check"] = self.precheck(p["args"].get("sql", ""), s.question, answers_from_events(s.events))
        verify_answer(s, self.store)

    def precheck(self, sql, question="", answers=()):
        g = check(sql)
        if not g.ok:
            return {"ok": False, "reason": g.reason}
        protected = protect(g.sql)
        if not protected.ok:
            return {"ok": False, "reason": protected.reason}
        try:
            plan = self.db.explain(protected.sql)
            return {"ok": True, "sql": protected.sql, "privacy_applied": protected.applied,
                    "intent_check": check_intent(question, protected.sql, answers),
                    "estimated_cost": plan["total_cost"],
                    "estimated_rows": plan["plan_rows"]}
        except Exception as e:
            return {"ok": False, "reason": f"EXPLAIN 실패: {e}"}

    def _pending(self, s, call_id, name):
        p = next((p for p in s.pending if p["call_id"] == call_id), None)
        if not p or p["name"] != name:
            raise BadRequest("대기 중인 호출이 아니다. 화면을 새로 고친다.")
        return p

    def approve(self, sid, call_id, approved: bool, sql=None, version=None):
        with self.store.session_lock(sid):
            return self._approve_locked(sid, call_id, approved, sql, version)

    def _approve_locked(self, sid, call_id, approved: bool, sql=None, version=None):
        s, mode, v = self._load(sid, version)
        p = self._pending(s, call_id, "run_sql")
        rt, tools = self.runtime(s, mode)
        original = p["args"].get("sql", "")
        edited = bool(sql and sql.strip() and sql.strip() != original.strip())
        if approved:
            final = sql.strip() if edited else original
            g = check(final)
            if not g.ok:
                raise BadRequest(f"수정한 SQL이 검사를 통과하지 못했다: {g.reason}")
            protected = protect(g.sql)
            if not protected.ok:
                raise BadRequest(f"SQL이 개인정보 검사를 통과하지 못했다: {protected.reason}")
            why = self.limits.acquire()
            if why:
                raise TooMany(why)
            try:
                # Persist before execution, including across crashes and workers.
                self.store.claim_sql(sid, call_id)
                tools.edited = edited
                args = {**p["args"], "sql": final}
                rt.trace.event("run_sql", grade_of("run_sql"), True, {**args, "sql": protected.sql})
                s.events[-1].update(by="user", call_id=call_id, edited=edited)
                out = rt.wrap("run_sql", rt.call("run_sql", args))
                if edited:
                    out = f"사용자가 SQL을 고쳐 승인했다. 실행한 SQL: {protected.sql}\n" + out
            finally:
                self.limits.release()
        else:
            rt.trace.event("run_sql", grade_of("run_sql"), False, p["args"])
            s.events[-1]["by"] = "user"
            self.store.audit(s.id, original, approved=False)
            out = REJECTED
        s.resolve(call_id, out)
        self.store.save_session(s, v)
        return self.view(sid)

    def answer(self, sid, call_id, text=None, option=None, version=None):
        with self.store.session_lock(sid):
            return self._answer_locked(sid, call_id, text, option, version)

    def _answer_locked(self, sid, call_id, text=None, option=None, version=None):
        s, _, v = self._load(sid, version)
        p = self._pending(s, call_id, "ask_user")
        reply = (option or text or "").strip()
        if not reply:
            raise BadRequest("답을 고르거나 입력한다.")
        blocked = input_gate(reply)
        if blocked:
            raise BadRequest(blocked)
        s.events.append({"turn": s.turns, "tool": "ask_user", "grade": "대화", "approved": True,
                         "args": {"answer": reply[:200]}, "by": "user"})
        s.resolve(p["call_id"], f"사용자 답: {reply}")
        self.store.save_session(s, v)
        return self.view(sid)

    # --- 보기 ---------------------------------------------------------------------------
    def view(self, sid):
        s, mode, v = self.store.load_session(sid)
        meta = self.store.session_meta(sid)
        results = []
        legacy_result = s.policy_version < 1
        for rid in ([] if legacy_result else s.results):
            try:
                r = self.store.get_result(rid)
                if not result_meets_policy(r):
                    legacy_result = True
                    break
                results.append({**{k: r[k] for k in ("id", "sql", "columns", "rows", "truncated")},
                                "privacy_filtered": privacy_filtered(r), **r.get("metadata", {}),
                                "intent_check": check_intent(s.question, r["sql"], answers_from_events(s.events))})
            except Exception:
                legacy_result = True
                break
        if legacy_result:
            message = "이전 조회 결과에는 현재 보호 기준이 적용되지 않았습니다. 새 질문을 시작해 주세요."
            return {"id": s.id, "question": s.question, "mode": mode, "status": "stopped",
                    "stop_reason": "보호 기준 변경", "answer": message, "answer_warning": None,
                    "held": [], "pending": [], "turns": s.turns, "tokens": s.tokens,
                    "input_tokens": s.input_tokens, "output_tokens": s.output_tokens,
                    "cost_usd": round(s.cost, 6), "seconds": round(s.seconds, 2),
                    "cost_limit_usd": self.config["max_cost_usd"], "trace": [], "events": [], "results": [],
                    "timeline": [{"kind": "question", "text": s.question}, {"kind": "stopped", "text": message}],
                    "version": v, "created_at": meta["created_at"], "updated_at": meta["updated_at"]}
        if s.status == "done" and s.answer:
            verify_answer(s, self.store)
        return {"id": s.id, "question": s.question, "mode": mode, "status": s.status,
                "stop_reason": s.stop_reason, "answer": s.answer, "answer_warning": s.answer_warning,
                "held": s.held, "pending": s.pending,
                "turns": s.turns, "tokens": s.tokens, "input_tokens": s.input_tokens,
                "output_tokens": s.output_tokens, "cost_usd": round(s.cost, 6), "seconds": round(s.seconds, 2),
                "cost_limit_usd": self.config["max_cost_usd"], "trace": s.trace, "events": s.events,
                "results": results, "timeline": timeline(s), "version": v,
                "created_at": meta["created_at"], "updated_at": meta["updated_at"]}


def timeline(s: AgentState):
    """화면용 대화·단계 목록. 입력 배열에서 도구 호출과 결과를 짝지어 만든다."""
    outs = {m["call_id"]: m["output"] for m in s.messages if m.get("type") == "function_call_output"}
    edited = {e["call_id"]: e["args"].get("sql") for e in s.events if e.get("edited") and e.get("call_id")}
    items = [{"kind": "question", "text": s.question}]
    turn_of, n = {}, 0
    for t in s.trace:
        for _ in t["tools"]:
            n += 1
            turn_of[n] = t["turn"]
    i = 0
    for m in s.messages:
        if m.get("type") != "function_call":
            continue
        i += 1
        try:
            args = json.loads(m.get("arguments") or "{}")
        except ValueError:
            args = {}
        out = outs.get(m["call_id"])
        items.append({"kind": "tool", "name": m["name"], "call_id": m["call_id"], "args": args,
                      "turn": turn_of.get(i), "grade": grade_of(m["name"]),
                      "output": None if out is None else _strip(out)[:1200],
                      "error": bool(out and out.startswith("error")), "pending": out is None,
                      "edited_sql": edited.get(m["call_id"])})
    if s.answer:
        items.append({"kind": "answer", "text": s.answer, "stop_reason": s.stop_reason})
    elif s.stop_reason and s.status == "stopped":
        items.append({"kind": "stopped", "text": s.stop_reason})
    return items
