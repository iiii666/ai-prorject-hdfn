"""평가 API 라우트(PLAN §4.6)."""
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..sql_agent import BadRequest, TooMany, Forbidden
from ..store import NotFound


class RunBody(BaseModel):
    taskset: str = Field(min_length=1, max_length=60)
    mode: str = "demo"
    config_overrides: dict = {}
    confirm: bool = False
    only: list[str] | None = None


def mount(app: FastAPI, svc, ApiError):
    def call(fn, *a):
        try:
            return fn(*a)
        except BadRequest as e:
            raise ApiError(400, str(e))
        except NotFound:
            raise ApiError(404, "평가 실행을 찾을 수 없다.")
        except TooMany as e:
            raise ApiError(429, str(e))
        except Forbidden as e:
            raise ApiError(403, str(e))

    @app.get("/lab/eval/tasksets")
    def tasksets():
        return {"tasksets": svc.tasksets()}

    @app.get("/lab/eval/tasksets/{name}/coverage")
    def coverage(name: str):
        return call(svc.coverage, name)

    @app.post("/lab/eval/runs")
    def create_run(body: RunBody):
        out = call(svc.create, body.taskset, body.mode, body.config_overrides, body.confirm, body.only)
        return JSONResponse(out, status_code=200 if out.get("confirm_required") else 202)

    @app.get("/lab/eval/runs")
    def runs():
        return {"runs": svc.runs()}

    @app.get("/lab/eval/runs/{run_id}")
    def run(run_id: str):
        return call(svc.view, run_id)

    @app.post("/lab/eval/runs/{run_id}/baseline")
    def baseline(run_id: str):
        return call(svc.set_baseline, run_id)

    @app.post("/lab/eval/runs/{run_id}/cancel")
    def cancel(run_id: str):
        return call(svc.cancel, run_id)

    @app.get("/lab/eval/compare")
    def compare(a: str, b: str):
        return call(svc.compare, a, b)
