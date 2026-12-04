"""재시도는 코어 밖 래퍼에서만 한다(bardroh day08/5-1). 인자·문법 오류는 재시도하지 않는다."""
import random
import time

RETRY_STATUS = {429, 503}


def retryable(e: Exception) -> bool:
    if getattr(e, "status_code", None) in RETRY_STATUS:
        return True
    name = type(e).__name__
    return name in {"APIConnectionError", "APITimeoutError", "OperationalError", "PoolTimeout"}


def with_retry(fn, tries=3, base=0.5, sleep=time.sleep):
    for attempt in range(1, tries + 1):
        try:
            return fn()
        except Exception as e:
            if attempt == tries or not retryable(e):
                raise
            sleep(base * 2 ** (attempt - 1) + random.random() * 0.1)
