from fastapi.testclient import TestClient

from agents.api import create_app
from agents.config import load_settings


class DownDb:
    def ping(self):
        raise RuntimeError("no db")


class UpDb:
    def ping(self):
        return True


def test_health_reports_service_db_and_key():
    app = create_app(settings=load_settings({"OPENAI_DEFAULT_MODEL": "m"}), db=UpDb())
    r = TestClient(app).get("/lab/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["model"] == "m"
    assert body["openai_key"] is False
    assert body["modes"] == ["demo"]


def test_health_with_db_down_still_answers():
    app = create_app(settings=load_settings({"OPENAI_API_KEY": "k"}), db=DownDb())
    body = TestClient(app).get("/lab/health").json()
    assert body["database"] == "error"
    assert body["modes"] == ["demo", "live"]
