"""운영 평가 서비스와 라우트(docs/agent-lab/ONLINE-EVAL-DESIGN.md §3·§5).

표본 추출 → 예상 비용 → (확인) → 채점 → 저장을 요청 안에서 동기로 한다. 서버당 1건, AI 채점은 비용 상한까지.
"""
import threading
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from pydantic import BaseModel, Field

from ..config import Settings
from ..harness.budget import BudgetExceeded, UsageBudget
from ..sql_agent import BadRequest, TooMany
from ..store import NotFound
from . import online as O


class OnlineRunBody(BaseModel):
    days: int = Field(default=7, ge=1, le=90)
    rate: float = Field(default=1.0, gt=0, le=1)
    scorer: str = "rules"
    max_n: int | None = Field(default=None, ge=1, le=200)
    confirm: bool = False


class GoldenBody(BaseModel):
    golden: bool


def _since(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


class OnlineEvalService:
    def __init__(self, store, settings: Settings, client=None):
        self.store, self.settings, self._client = store, settings, client
        self.lock = threading.Lock()

    def _scorer(self, scorer):
        if scorer == "rules":
            return O.RuleScorer()
        from openai import OpenAI
        budget = UsageBudget(self.settings.online_cost_limit_usd, self.settings.prices)
        return O.LlmScorer(self._client or OpenAI(max_retries=0), self.settings.lower_model,
                           self.settings.lower_model, self.settings.embedding_model, budget)

    def run(self, days=7, rate=1.0, scorer="rules", max_n=None, confirm=False):
        if scorer not in ("rules", "llm"):
            raise BadRequest("scorer는 rules 또는 llm이다.")
        if scorer == "llm" and not self.settings.has_key:
            raise BadRequest("OpenAI API 키가 없어 AI 채점을 할 수 없다. 규칙 채점을 사용한다.")
        cap = min(max_n or O.MAX_N[scorer], O.MAX_N[scorer])
        cases = self.store.online_cases(_since(days), scorer)
        picked = O.pick(cases, rate, cap)
        try:
            est = O.estimate(picked, scorer, self.settings)
        except ValueError as e:
            raise BadRequest(str(e)) from None
        plan = {"scorer": scorer, "days": days, "rate": rate, "max_n": cap, "eligible": len(cases),
                "picked": len(picked), "estimate_usd": est, "cost_limit_usd": self.settings.online_cost_limit_usd}
        if not confirm:
            return {"confirm_required": True, **plan}
        if scorer == "llm" and est > self.settings.online_cost_limit_usd:
            raise BadRequest("예상 비용이 운영 평가 비용 상한을 넘는다. 표본 비율이나 건수를 줄인다.")
        if not self.lock.acquire(blocking=False):
            raise TooMany("운영 평가는 서버당 한 번에 1건만 실행한다.")
        try:
            sc = self._scorer(scorer)
            done, stopped = 0, None
            for c in picked:
                try:
                    row = O.evaluate_case(c, sc)
                except BudgetExceeded:
                    stopped = "비용 상한에 닿아 멈췄다"
                    break
                self.store.add_online_eval(row)
                done += 1
            cost = round(sc.budget.used, 6) if sc.budget else 0.0
        finally:
            self.lock.release()
        return {"confirm_required": False, **plan, "evaluated": done, "cost_usd": cost, "stopped": stopped}

    def summary(self, days=30, scorer=None):
        rows = self._rows(days, scorer)
        return {"days": days, "scorer": scorer, **O.summarize(rows)}

    def cases(self, days=30, scorer=None, low=True, limit=50):
        rows = self._rows(days, scorer)
        if low:
            rows = [r for r in rows if O.is_low(r)]
        # 낮은 점수 먼저: 2차 판정이 틀렸다고 본 것 → 근거율 → 관련성
        rows.sort(key=lambda r: ((r.get("recheck") or {}).get("verdict") != "unjustified",
                                 r["groundedness"] if r.get("groundedness") is not None else 2,
                                 r["relevancy"] if r.get("relevancy") is not None else 2))
        return {"cases": rows[:limit], "n": len(rows)}

    def _rows(self, days, scorer):
        rows = self.store.online_evals(_since(days))
        return [r for r in rows if not scorer or r["scorer"] == scorer]

    def set_golden(self, eid, flag):
        return self.store.set_online_golden(eid, flag)

    def golden(self):
        return {"candidates": [O.to_candidate(r) for r in self.store.online_golden()]}


def mount(app: FastAPI, svc: OnlineEvalService, ApiError):
    def call(fn, *a):
        try:
            return fn(*a)
        except BadRequest as e:
            raise ApiError(400, str(e))
        except NotFound:
            raise ApiError(404, "운영 평가 사례를 찾을 수 없다.")
        except TooMany as e:
            raise ApiError(429, str(e))

    def check_scorer(scorer):
        if scorer not in (None, "", "rules", "llm"):
            raise ApiError(400, "scorer는 rules 또는 llm이다.")
        return scorer or None

    @app.post("/lab/eval/online/runs")
    def online_run(body: OnlineRunBody):
        return call(svc.run, body.days, body.rate, body.scorer, body.max_n, body.confirm)

    @app.get("/lab/eval/online/summary")
    def online_summary(days: int = 30, scorer: str | None = None):
        if not 1 <= days <= 90:
            raise ApiError(400, "days는 1~90이다.")
        return call(svc.summary, days, check_scorer(scorer))

    @app.get("/lab/eval/online/cases")
    def online_cases(days: int = 30, scorer: str | None = None, low: bool = True):
        if not 1 <= days <= 90:
            raise ApiError(400, "days는 1~90이다.")
        return call(svc.cases, days, check_scorer(scorer), low)

    @app.put("/lab/eval/online/cases/{eid}/golden")
    def online_golden_mark(eid: str, body: GoldenBody):
        return call(svc.set_golden, eid, body.golden)

    @app.get("/lab/eval/online/golden")
    def online_golden():
        return svc.golden()
