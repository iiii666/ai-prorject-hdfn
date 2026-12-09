"""환경 설정. 루트 .env를 읽고(이미 있는 환경변수가 우선) 모델명, 단가표, 포트를 정한다."""
import os
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env", override=False)

# 백만 토큰당 (입력, 출력) 달러. bardroh 노트북의 PRICES와 같은 형식이다.
# 실제 단가는 OpenAI 가격표로 확인한 뒤 LAB_PRICES(JSON)로 덮어쓸 수 있다.
PRICES: dict[str, tuple[float, float]] = {
    "gpt-5.4-mini": (0.75, 4.50),
    "gpt-5.4": (2.50, 15.00),
    "gpt-5.5": (5.00, 30.00),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "text-embedding-3-small": (0.02, 0.0),     # 운영 평가 관련성(임베딩은 출력 토큰이 없다)
    "text-embedding-3-large": (0.13, 0.0),
    "demo-rules": (0.0, 0.0),
}


@dataclass(frozen=True)
class Settings:
    default_model: str
    lower_model: str
    port: int
    cost_limit_usd: float
    has_key: bool
    prices: dict
    steps_per_minute: int = 12
    eval_cost_limit_usd: float = 5.0
    eval_max_seconds: int = 900
    auth_mode: str = "local"
    cookie_secure: bool = True
    privacy_window_seconds: int = 3600
    embedding_model: str = "text-embedding-3-small"
    online_cost_limit_usd: float = 0.50


def load_settings(env: Mapping[str, str]) -> Settings:
    default = env.get("OPENAI_DEFAULT_MODEL") or env.get("OPENAI_MODEL") or "gpt-4.1-mini"
    prices = dict(PRICES)
    if env.get("LAB_PRICES"):
        import json
        prices.update({k: tuple(v) for k, v in json.loads(env["LAB_PRICES"]).items()})
    auth_mode = (env.get("LAB_AUTH_MODE") or "local").lower()
    if auth_mode not in ("local", "shared"):
        raise ValueError("LAB_AUTH_MODE는 local 또는 shared다")
    privacy_window = int(env.get("LAB_PRIVACY_WINDOW_SECONDS") or 3600)
    if not 60 <= privacy_window <= 86400:
        raise ValueError("LAB_PRIVACY_WINDOW_SECONDS는 60~86400이어야 한다")
    return Settings(
        default_model=default,
        lower_model=env.get("OPENAI_LOWER_MODEL") or default,
        port=int(env.get("LAB_PORT") or 3002),
        cost_limit_usd=float(env.get("LAB_COST_LIMIT_USD") or 0.50),
        has_key=bool(env.get("OPENAI_API_KEY")),
        prices=prices,
        steps_per_minute=int(env.get("LAB_STEPS_PER_MINUTE") or 12),
        eval_cost_limit_usd=float(env.get("LAB_EVAL_COST_LIMIT_USD") or 5.0),
        eval_max_seconds=int(env.get("LAB_EVAL_MAX_SECONDS") or 900),
        auth_mode=auth_mode,
        cookie_secure=(env.get("LAB_COOKIE_SECURE") or "true").lower() not in ("false", "0"),
        privacy_window_seconds=privacy_window,
        embedding_model=env.get("OPENAI_EMBEDDING_MODEL") or "text-embedding-3-small",
        online_cost_limit_usd=float(env.get("LAB_ONLINE_COST_LIMIT_USD") or 0.50),
    )


def price(model: str, prices: Mapping[str, tuple[float, float]] = PRICES) -> tuple[float, float]:
    key = next((k for k in sorted(prices, key=len, reverse=True) if (model or "").startswith(k)), None)
    if key is None:
        raise ValueError(f"모델 '{model}'의 단가가 등록되지 않았다. LAB_PRICES를 설정한다.")
    rate = prices[key]
    if len(rate) != 2 or not all(isinstance(p, (int, float)) and math.isfinite(p) and p >= 0 for p in rate):
        raise ValueError(f"모델 '{model}'의 단가가 올바르지 않다")
    return rate


def cost_usd(model: str, input_tokens: int, output_tokens: int, prices=PRICES) -> float:
    p_in, p_out = price(model, prices)
    return input_tokens / 1e6 * p_in + output_tokens / 1e6 * p_out


SETTINGS = load_settings(os.environ)
