import pytest

from agents.config import load_settings, price, cost_usd
from agents.db import conninfo_from_env
from psycopg.conninfo import conninfo_to_dict


def test_default_model_falls_back_to_openai_model():
    s = load_settings({"OPENAI_MODEL": "gpt-x"})
    assert s.default_model == "gpt-x"
    assert s.lower_model == "gpt-x"


def test_default_and_lower_model_from_env():
    s = load_settings({"OPENAI_DEFAULT_MODEL": "a", "OPENAI_LOWER_MODEL": "b", "OPENAI_MODEL": "c"})
    assert (s.default_model, s.lower_model) == ("a", "b")


def test_port_and_cost_limit():
    s = load_settings({"LAB_PORT": "4000", "LAB_COST_LIMIT_USD": "0.25"})
    assert s.port == 4000 and s.cost_limit_usd == 0.25
    assert load_settings({}).port == 3002


def test_has_key():
    assert load_settings({"OPENAI_API_KEY": "sk-x"}).has_key
    assert not load_settings({}).has_key


def test_price_uses_longest_prefix():
    prices = {"gpt-5.4": (2.5, 15.0), "gpt-5.4-mini": (0.75, 4.5)}
    assert price("gpt-5.4-mini-2026", prices) == (0.75, 4.5)
    assert price("gpt-5.4-2026", prices) == (2.5, 15.0)
    with pytest.raises(ValueError):
        price("unknown", prices)
    assert cost_usd("gpt-5.4", 1_000_000, 100_000, prices) == 2.5 + 1.5


def test_steps_per_minute_default_and_env():
    # 분당 step 한도(PLAN §4 T4-5). CI의 빠른 로컬 DB에서 스모크가 한도에 걸리지 않게 환경변수로 올릴 수 있다.
    assert load_settings({}).steps_per_minute == 12
    assert load_settings({"LAB_STEPS_PER_MINUTE": "120"}).steps_per_minute == 120


def test_remote_database_requires_verified_tls_and_preserves_ca_path():
    env = {"DB_HOST": "db.example.com", "DB_SSL": "require", "DB_SSL_CA": "C:/certs/my ca.pem"}
    cfg = conninfo_to_dict(conninfo_from_env(env))
    assert cfg["sslmode"] == "verify-full" and cfg["sslrootcert"] == "C:/certs/my ca.pem"
    with pytest.raises(ValueError):
        conninfo_from_env({"DB_HOST": "db.example.com", "DB_SSL": "false"})
    assert conninfo_to_dict(conninfo_from_env({"DB_HOST": "127.0.0.1"}))["sslmode"] == "disable"
