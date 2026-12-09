import pytest

from agents.config import load_settings, price, price_known, cost_usd
from agents.db import conninfo_from_env
from psycopg.conninfo import conninfo_to_dict


def test_default_model_falls_back_to_openai_model():
    s = load_settings({"OPENAI_MODEL": "gpt-x"})
    assert s.default_model == "gpt-x"
    assert s.lower_model == "gpt-x"


def test_default_and_lower_model_from_env():
    s = load_settings({"OPENAI_DEFAULT_MODEL": "a", "OPENAI_LOWER_MODEL": "b", "OPENAI_MODEL": "c"})
    assert (s.default_model, s.lower_model) == ("a", "b")


def test_judge_model_defaults_to_lower_and_can_be_set_stronger():
    base = load_settings({"OPENAI_DEFAULT_MODEL": "strong", "OPENAI_LOWER_MODEL": "small"})
    assert base.judge_model == "small"                       # 지정이 없으면 기존 동작
    s = load_settings({"OPENAI_DEFAULT_MODEL": "strong", "OPENAI_LOWER_MODEL": "small", "LAB_JUDGE_MODEL": "stronger"})
    assert s.judge_model == "stronger"                       # 풀이 모델보다 높은 판정자를 따로 지정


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
    assert price("unknown", prices) == (2.5, 15.0)      # 모르는 모델은 가장 비싼 등록 단가로 가정한다
    assert price_known("gpt-5.4-x", prices) and not price_known("unknown", prices)
    with pytest.raises(ValueError):
        price("unknown", {})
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


def test_official_prices_for_selectable_models():
    """평가 화면에서 고를 수 있는 모델은 모두 공식 단가(Standard, 짧은 컨텍스트)가 등록돼 있다."""
    from agents.config import PRICES
    from agents.eval.runner import ALLOWED_MODELS
    expected = {"gpt-5.6-sol": (5.0, 30.0), "gpt-5.6-terra": (2.0, 12.0), "gpt-6-sol": (2.0, 10.0),
                "gpt-6-astra": (10.0, 50.0), "gpt-6-luna": (0.1, 0.5), "gpt-6.1-sol": (2.0, 10.0),
                "gpt-6.1-terra": (1.0, 5.0), "gpt-6.2-sol": (2.0, 10.0)}
    assert set(expected) == set(ALLOWED_MODELS)
    for m, rate in expected.items():
        assert price_known(m, PRICES) and price(m, PRICES) == rate
