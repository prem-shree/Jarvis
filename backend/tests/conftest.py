import pytest
from fastapi.testclient import TestClient

from jarvis.config import Settings
from jarvis.main import create_app
from tests.fakes import FakeClient


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        anthropic_api_key="test-key",
        db_path=tmp_path / "jarvis.db",
        frontend_dist=tmp_path / "no-dist",
    )


@pytest.fixture
def fake_client():
    return FakeClient()


@pytest.fixture
def client(settings, fake_client):
    app = create_app(settings, llm_client=fake_client)
    with TestClient(app) as c:
        yield c
