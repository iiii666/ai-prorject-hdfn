import os

import pytest


def _has_db():
    return bool(os.environ.get("DATABASE_URL") or os.environ.get("DB_HOST"))


@pytest.fixture(scope="session")
def pg():
    """실제 PostgreSQL(Supabase 또는 로컬). 설정이 없으면 통합 테스트를 건너뛴다."""
    from agents.config import SETTINGS  # noqa: F401  (.env 로드)
    if not _has_db():
        pytest.skip("DATABASE_URL/DB_* 가 없어 PG 통합 테스트를 건너뜀")
    from agents.db import Database
    db = Database.from_env()
    db.migrate()
    yield db
    db.close()
