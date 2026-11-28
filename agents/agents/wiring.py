"""실제 의존성(DB, 저장소, 모델)을 묶어 앱을 만든다. 테스트는 create_app에 가짜를 넣는다."""
from .api import create_app
from .config import SETTINGS


def build_app():
    return create_app(settings=SETTINGS)
