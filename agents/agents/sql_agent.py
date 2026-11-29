"""SQL 에이전트 세션 서비스: create / step / approve / answer (PLAN §4.3, §4.6).

게이트에 걸리면 루프를 멈추고 입력 배열을 저장한다. 승인·답변이 오면 function_call_output을 붙여 이어간다
(bardroh day10/17 패턴). 세션은 저장소에 있으므로 서버가 재시작되어도 이어갈 수 있다.
"""
import json
import threading
import time
from collections import deque

from .config import Settings
from .harness.core import CONFIG, Runtime, run
from .harness.fake_model import DemoModel, FakeClient
from .harness.policy import input_gate, output_gate, numbers_in, grade_of
from .harness.session import AgentState
from .sqlguard import check
from .store import Conflict
from .tools.sql_tools import TOOLS, SqlTools

REJECTED = ("사용자가 실행을 거절했다. 같은 SQL을 다시 실행하지 말고, 조건을 좁히는 등 다른 방법을 제안하거나 "
            "ask_user로 무엇을 바꿀지 묻는다.")


class BadRequest(Exception):
    pass


class TooMany(Exception):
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
    seen = set()
    for m in s.messages:
        if m.get("type") == "function_call_output" and not m["output"].startswith("error"):
            seen |= numbers_in(m["output"])
    return output_gate(s.answer or "", seen, s.question)


def _strip(out: str) -> str:
    if out.startswith("<데이터>"):
        out = out[len("<데이터>\n"): out.rfind("\n</데이터>")]
    return out


class SqlAgentService:
    def __init__(self, store, db, settings: Settings, limits=None, live_client=None, config=None):
        self.store, self.db, self.settings = store, db, settings
        self.limits = limits or Limits(per_minute=settings.steps_per_minute)
        self._live = live_client
        self.config = config or dict(CONFIG)

    # --- 구성 ---------------------------------------------------------------------------
    def client(self, mode):
        if mode == "demo":
            return FakeClient(DemoModel()), DemoModel.model
        if not self.settings.has_key:
            raise BadRequest("OpenAI API 키가 없어 실제 AI 모드를 쓸 수 없다. 샘플 시연 모드를 사용한다.")
        if self._live is None:
            from openai import OpenAI
            self._live = OpenAI()
        return self._live, self.config["model"]

    def runtime(self, s: AgentState, mode, approve=lambda n, a: None):
        client, model = self.client(mode)
        tools = SqlTools(self.db, self.store, s.id, self.config, events=s.events)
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
        return s, mode, v

    def step(self, sid, version=None):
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
                p["check"] = self.precheck(p["args"].get("sql", ""))
        s.held = held_numbers(s)

    def precheck(self, sql):
        g = check(sql)
        if not g.ok:
            return {"ok": False, "reason": g.reason}
        try:
            plan = self.db.explain(g.sql)
            return {"ok": True, "estimated_cost": plan["total_cost"], "estimated_rows": plan["plan_rows"]}
        except Exception as e:
            return {"ok": False, "reason": f"EXPLAIN 실패: {e}"}

    def _pending(self, s, call_id, name):
        p = next((p for p in s.pending if p["call_id"] == call_id), None)
        if not p or p["name"] != name:
            raise BadRequest("대기 중인 호출이 아니다. 화면을 새로 고친다.")
        return p

    def approve(self, sid, call_id, approved: bool, sql=None, version=None):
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
            tools.edited = edited
            args = {**p["args"], "sql": final}
            rt.trace.event("run_sql", grade_of("run_sql"), True, args)
            s.events[-1].update(by="user", call_id=call_id, edited=edited)
            out = rt.wrap("run_sql", rt.call("run_sql", args))
            if edited:
                out = f"사용자가 SQL을 고쳐 승인했다. 실행한 SQL: {g.sql}\n" + out
        else:
            rt.trace.event("run_sql", grade_of("run_sql"), False, p["args"])
            s.events[-1]["by"] = "user"
            self.store.audit(s.id, original, approved=False)
            out = REJECTED
        s.resolve(call_id, out)
        self.store.save_session(s, v)
        return self.view(sid)

    def answer(self, sid, call_id, text=None, option=None, version=None):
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
        for rid in s.results:
            try:
                r = self.store.get_result(rid)
                results.append({k: r[k] for k in ("id", "sql", "columns", "rows", "truncated")})
            except Exception:
                pass
        return {"id": s.id, "question": s.question, "mode": mode, "status": s.status,
                "stop_reason": s.stop_reason, "answer": s.answer, "held": s.held, "pending": s.pending,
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
