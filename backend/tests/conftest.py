import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import create_app


@pytest.fixture
def make_client():
    def _make(**overrides) -> TestClient:
        settings = Settings(_env_file=None, **overrides)
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: settings
        return TestClient(app)

    return _make
