import os

import pytest

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def _has_db():
    return bool(os.environ.get("DATABASE_URL") or os.environ.get("DB_HOST"))


def _db_host():
    from psycopg.conninfo import conninfo_to_dict
    from agents.db import conninfo_from_env
    return conninfo_to_dict(conninfo_from_env()).get("host")


@pytest.fixture(scope="session")
def pg():
    """로컬 PostgreSQL에서만 도는 통합 테스트. 설정이 없거나 원격이면 건너뛴다.

    이 픽스처는 migrate()를 돌리고 테스트가 행을 쓰고 지운다. 루트 .env는 원격 Supabase를 가리키므로
    그대로 두면 테스트가 원격에 마이그레이션을 적용하고 행을 남긴다(2026-12-08 사고). 원격 스키마가
    코드와 맞는지는 읽기 전용 `python -m agents.schema_check`로 확인한다."""
    from agents.config import SETTINGS  # noqa: F401  (.env 로드)
    if not _has_db():
        pytest.skip("DATABASE_URL/DB_* 가 없어 PG 통합 테스트를 건너뜀")
    host = _db_host()
    if host not in LOCAL_HOSTS:
        pytest.skip(f"원격 DB({host})에서는 PG 통합 테스트를 돌리지 않는다. "
                    "DATABASE_URL을 로컬 PG(127.0.0.1)로 지정한다")
    from agents.db import Database
    db = Database.from_env()
    db.migrate()
    yield db
    db.close()
