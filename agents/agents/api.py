"""FastAPI 라우트. 얇은 HTTP 계층이고 실제 일은 서비스 객체가 한다."""
import os
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import SETTINGS, Settings
from .sqlguard import check
from .store import Conflict, NotFound
from .auth import AuthService, LOCAL, current_principal, set_principal, reset_principal
from .eval.runner import ALLOWED_MODELS, DEFAULT_JUDGE_EFFORT

COOKIE = "agent_lab_session"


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


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=512)


def create_app(settings: Settings = SETTINGS, db=None, sql=None, evals=None, auth=None, online=None) -> FastAPI:
    app = FastAPI(title="AI 에이전트 랩", docs_url=None, redoc_url=None)
    store = sql.store if sql is not None else (evals.store if evals is not None else None)
    auth = auth or (AuthService(store) if settings.auth_mode == "shared" and store is not None else None)

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        origin = request.headers.get("origin")
        host = request.headers.get("host", "")
        allowed = {f"http://{host}", f"https://{host}", os.environ.get("APP_ORIGIN", "")}
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin not in allowed:
            return JSONResponse({"error": "같은 사이트에서만 변경할 수 있습니다."}, status_code=403)
        if settings.auth_mode != "shared":
            return await call_next(request)
        token = request.cookies.get(COOKIE, "")
        principal = await run_in_threadpool(auth.authenticate, token) if auth and token else None
        request.state.principal = principal
        if principal is None and request.url.path not in ("/lab/health", "/lab/auth/login"):
            return JSONResponse({"error": "로그인이 필요합니다."}, status_code=401)
        context = set_principal(principal or LOCAL)
        try:
            return await call_next(request)
        finally:
            reset_principal(context)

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
    def health(request: Request):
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
            "judge_model": settings.judge_model,
            "allowed_models": list(ALLOWED_MODELS),
            "judge_effort": DEFAULT_JUDGE_EFFORT,
            "openai_key": settings.has_key,
            "modes": ["demo", "live"] if settings.has_key else ["demo"],
            "cost_limit_usd": settings.cost_limit_usd,
            "auth_required": settings.auth_mode == "shared",
            "authenticated": settings.auth_mode != "shared" or bool(getattr(request.state, "principal", None)),
            "role": (getattr(request.state, "principal", None) or LOCAL).role if
                    settings.auth_mode != "shared" or getattr(request.state, "principal", None) else None,
        }

    @app.post("/lab/auth/login")
    def login(body: LoginBody):
        if settings.auth_mode != "shared" or auth is None:
            raise ApiError(503, "공유 계정 인증이 준비되지 않았습니다.")
        try:
            token = auth.login(body.username, body.password)
        except ValueError as e:
            raise ApiError(429 if "너무 많" in str(e) else 401, str(e)) from None
        response = JSONResponse({"authenticated": True})
        response.set_cookie(COOKIE, token, httponly=True, secure=settings.cookie_secure, samesite="strict",
                            max_age=8 * 60 * 60, path="/")
        return response

    @app.get("/lab/auth/me")
    def me():
        principal = current_principal()
        return {"username": principal.username, "role": principal.role, "mode": settings.auth_mode}

    @app.post("/lab/auth/logout")
    def logout(request: Request):
        if auth:
            auth.logout(request.cookies.get(COOKIE, ""))
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(COOKIE, path="/", httponly=True, secure=settings.cookie_secure, samesite="strict")
        return response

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
        def delete():
            with svc.store.session_lock(sid):
                svc.store.load_session(sid)  # 없으면 404
                svc.store.delete_session(sid)
        call(delete)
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

    @app.get("/lab/privacy")
    def privacy_status():
        """고객 집계 보호 기간이 끝나기까지 남은 시간. 새 고객 집계 질문은 이 시간이 지나야 할 수 있다."""
        remaining = store.privacy_remaining_seconds() if store is not None and hasattr(store, "privacy_remaining_seconds") else 0
        return {"window_seconds": settings.privacy_window_seconds, "remaining_seconds": remaining}

    @app.get("/lab/sql/saved")
    def list_saved():
        # Earlier clients could set this field without any verification.
        return {"saved": [{**item, "verified": False} for item in need(sql).store.list_saved()]}

    @app.post("/lab/sql/saved", status_code=201)
    def save_query(body: SavedBody):
        g = check(body.sql)
        if not g.ok:
            raise ApiError(400, f"저장할 SQL이 검사를 통과하지 못했다: {g.reason}")
        # A caller cannot certify a query by setting a request field.
        return need(sql).store.save_query(body.title.strip(), body.question.strip(), g.sql, False)

    if evals is not None:
        from .eval.routes import mount
        mount(app, evals, ApiError)

    if online is not None:
        from .eval.online_service import mount as mount_online
        mount_online(app, online, ApiError)

    return app
