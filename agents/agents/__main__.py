"""uv run python -m agents → 127.0.0.1:LAB_PORT 에서 FastAPI 서비스를 띄운다."""
import uvicorn

from .config import SETTINGS
from .wiring import build_app

if __name__ == "__main__":
    uvicorn.run(build_app(), host="127.0.0.1", port=SETTINGS.port, log_level="info")
