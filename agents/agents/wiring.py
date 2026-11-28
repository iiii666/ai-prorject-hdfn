"""실제 의존성(DB, 저장소, 모델)을 묶어 앱을 만든다. 테스트는 create_app에 가짜를 넣는다."""
import logging

from .api import create_app
from .config import SETTINGS

log = logging.getLogger("agent-lab")


def build_app():
    from .db import Database
    from .sql_agent import SqlAgentService
    from .store import PgStore
    try:
        db = Database.from_env()
        db.migrate()
    except Exception as e:  # DB가 없어도 health는 응답해서 화면이 원인을 보여 줄 수 있게 한다
        log.error("DB 연결/마이그레이션 실패: %s", type(e).__name__)
        return create_app(settings=SETTINGS, db=None)
    store = PgStore(db)
    sql = SqlAgentService(store=store, db=db, settings=SETTINGS)
    evals = None
    try:
        from .eval.service import EvalService
        evals = EvalService(store=store, db=db, settings=SETTINGS)
    except ImportError:
        pass
    return create_app(settings=SETTINGS, db=db, sql=sql, evals=evals)
