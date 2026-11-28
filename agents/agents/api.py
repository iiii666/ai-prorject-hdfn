"""FastAPI 라우트. 얇은 HTTP 계층이고 실제 일은 서비스 객체가 한다."""
from fastapi import FastAPI

from .config import SETTINGS, Settings


def create_app(settings: Settings = SETTINGS, db=None) -> FastAPI:
    app = FastAPI(title="AI 에이전트 랩", docs_url=None, redoc_url=None)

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

    return app
