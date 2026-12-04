"""FastAPI 라우트. 얇은 HTTP 계층이고 실제 일은 서비스 객체가 한다."""
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import SETTINGS, Settings
from .sqlguard import check
from .store import Conflict, NotFound


class ApiError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class CreateBody(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    mode: str = "demo"


class StepBody(BaseModel):
    version: int | None = None


class ApproveBody(BaseModel):
    call_id: str
    approved: bool
    sql: str | None = Field(default=None, max_length=8000)
    version: int | None = None


class AnswerBody(BaseModel):
    call_id: str
    text: str | None = Field(default=None, max_length=500)
    option: str | None = Field(default=None, max_length=200)
    version: int | None = None


class SavedBody(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    question: str = Field(min_length=1, max_length=2000)
    sql: str = Field(min_length=1, max_length=8000)
    verified: bool = False


def create_app(settings: Settings = SETTINGS, db=None, sql=None, evals=None) -> FastAPI:
    app = FastAPI(title="AI 에이전트 랩", docs_url=None, redoc_url=None)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError):
        return JSONResponse({"error": e.message}, status_code=e.status)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, e: RequestValidationError):
        first = e.errors()[0] if e.errors() else {}
        where = ".".join(str(x) for x in first.get("loc", [])[1:])
        return JSONResponse({"error": f"요청 값이 올바르지 않다: {where} {first.get('msg', '')}".strip()},
                            status_code=400)

    def call(fn, *a, **kw):
        from .sql_agent import BadRequest, TooMany
        try:
            return fn(*a, **kw)
        except BadRequest as e:
            raise ApiError(400, str(e))
        except NotFound:
            raise ApiError(404, "세션을 찾을 수 없다.")
        except Conflict:
            raise ApiError(409, "다른 요청이 먼저 세션을 바꿨다. 화면을 새로 고친 뒤 다시 시도한다.")
        except TooMany as e:
            raise ApiError(429, str(e))

    def need(svc):
        if svc is None:
            raise ApiError(503, "에이전트 서비스의 DB가 준비되지 않았다. /lab/health를 확인한다.")
        return svc

    @app.get("/lab/health")
    def health():
        try:
            database = "ok" if db and db.ping() else "unconfigured"
        except Exception:
            database = "error"
        return {
            "status": "ok",
            "service": "agent-lab",
            "database": database,
            "model": settings.default_model,
            "lower_model": settings.lower_model,
            "openai_key": settings.has_key,
            "modes": ["demo", "live"] if settings.has_key else ["demo"],
            "cost_limit_usd": settings.cost_limit_usd,
        }

    # --- SQL 에이전트 ---------------------------------------------------------------------
    @app.post("/lab/sql/sessions", status_code=201)
    def create_session(body: CreateBody):
        return call(need(sql).create, body.question, body.mode)

    @app.get("/lab/sql/sessions")
    def list_sessions():
        return {"sessions": need(sql).store.list_sessions("sql")}

    @app.get("/lab/sql/sessions/{sid}")
    def get_session(sid: str):
        return call(need(sql).view, sid)

    @app.delete("/lab/sql/sessions/{sid}")
    def delete_session(sid: str):
        svc = need(sql)
        call(svc.store.load_session, sid)  # 없으면 404
        svc.store.delete_session(sid)
        return {"deleted": sid}

    @app.post("/lab/sql/sessions/{sid}/step")
    def step(sid: str, body: StepBody):
        return call(need(sql).step, sid, body.version)

    @app.post("/lab/sql/sessions/{sid}/approve")
    def approve(sid: str, body: ApproveBody):
        return call(need(sql).approve, sid, body.call_id, body.approved, body.sql, body.version)

    @app.post("/lab/sql/sessions/{sid}/answer")
    def answer(sid: str, body: AnswerBody):
        return call(need(sql).answer, sid, body.call_id, body.text, body.option, body.version)

    @app.get("/lab/sql/saved")
    def list_saved():
        return {"saved": need(sql).store.list_saved()}

    @app.post("/lab/sql/saved", status_code=201)
    def save_query(body: SavedBody):
        g = check(body.sql)
        if not g.ok:
            raise ApiError(400, f"저장할 SQL이 검사를 통과하지 못했다: {g.reason}")
        return need(sql).store.save_query(body.title.strip(), body.question.strip(), g.sql, body.verified)

    if evals is not None:
        from .eval.routes import mount
        mount(app, evals, ApiError)

    return app
