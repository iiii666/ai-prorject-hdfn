from fastapi.testclient import TestClient

from agents.api import create_app
from agents.auth import AuthService, password_hash
from agents.config import load_settings
from agents.eval.service import EvalService
from agents.sql_agent import SqlAgentService
from agents.store import MemoryStore
from fakes import FakeDb


def test_shared_login_owner_isolation_logout_and_admin_role():
    settings = load_settings({"LAB_AUTH_MODE": "shared", "LAB_COOKIE_SECURE": "false"})
    db, store = FakeDb(), MemoryStore()
    store.auth_create_user("alice", password_hash("alice-password-123"), "admin")
    store.auth_create_user("bob", password_hash("bob-password-12345"), "user")
    sql = SqlAgentService(store, db, settings)
    evals = EvalService(store, db, settings)
    app = create_app(settings, db=db, sql=sql, evals=evals, auth=AuthService(store))
    alice, bob = TestClient(app), TestClient(app)
    assert alice.get("/lab/sql/sessions").status_code == 401
    assert alice.get("/lab/health").json()["authenticated"] is False
    assert alice.post("/lab/auth/login", json={"username": "alice", "password": "wrong"}).status_code == 401
    assert alice.post("/lab/auth/login", json={"username": "alice", "password": "alice-password-123"}).status_code == 200
    assert alice.get("/lab/auth/me").json()["role"] == "admin"
    session = alice.post("/lab/sql/sessions", json={"question": "점포별 매출", "mode": "demo"}).json()
    assert bob.post("/lab/auth/login", json={"username": "bob", "password": "bob-password-12345"}).status_code == 200
    assert bob.get("/lab/sql/sessions").json()["sessions"] == []
    assert bob.get(f"/lab/sql/sessions/{session['id']}").status_code == 404
    assert bob.delete(f"/lab/sql/sessions/{session['id']}").status_code == 404
    assert bob.post("/lab/eval/runs/nope/baseline").status_code == 403
    assert alice.post("/lab/auth/logout").status_code == 200
    assert alice.get("/lab/sql/sessions").status_code == 401


def test_password_change_revokes_active_session_and_blocks_cross_origin():
    settings = load_settings({"LAB_AUTH_MODE": "shared", "LAB_COOKIE_SECURE": "false"})
    db, store = FakeDb(), MemoryStore()
    store.auth_create_user("alice", password_hash("alice-password-123"), "user")
    app = create_app(settings, db=db, sql=SqlAgentService(store, db, settings), auth=AuthService(store))
    client = TestClient(app)
    assert client.post("/lab/auth/login", json={"username": "alice", "password": "alice-password-123"},
                       headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/lab/auth/login", json={"username": "alice", "password": "alice-password-123"}).status_code == 200
    store.auth_update_user("alice", password_hash=password_hash("new-password-1234"))
    assert client.get("/lab/auth/me").status_code == 401
