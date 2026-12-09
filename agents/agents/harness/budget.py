"""Track model usage and bound each request by the remaining budget."""
import json
import math

from ..config import cost_usd, price


class BudgetExceeded(Exception):
    pass


class UsageBudget:
    def __init__(self, limit, prices, used=0.0):
        """limit이 None이면 한도 없이 사용량만 집계한다(평가 실행)."""
        if limit is not None and (not math.isfinite(limit) or limit <= 0):
            raise ValueError("비용 한도는 0보다 커야 한다")
        self.limit = None if limit is None else float(limit)
        self.prices, self.used = prices, float(used)

    def output_limit(self, model, request, maximum):
        if self.limit is None:
            return maximum
        p_in, p_out = price(model, self.prices)
        # UTF-8 bytes conservatively bound token count for normal BPE input.
        # Include protocol overhead; actual provider accounting can still differ.
        input_bound = len(json.dumps(request, ensure_ascii=False, default=str).encode("utf-8")) + 4096
        available = self.limit - self.used - input_bound * p_in / 1e6
        if available <= 0:
            raise BudgetExceeded("남은 비용 한도로 모델 호출을 시작할 수 없다")
        if p_out:
            maximum = min(maximum, int(available * 1e6 / p_out))
        if maximum < 64:
            raise BudgetExceeded("남은 비용 한도로 응답을 생성할 수 없다")
        return maximum

    def charge(self, model, input_tokens, output_tokens):
        cost = cost_usd(model, input_tokens, output_tokens, self.prices)
        self.used += cost
        return cost
