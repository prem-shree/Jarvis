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
        recordings_dir=tmp_path / "recordings",
        stt_preload=False,      # tests that want it turn it on
    )


@pytest.fixture
def fake_client():
    return FakeClient()


@pytest.fixture
def client(settings, fake_client):
    app = create_app(settings, llm_client=fake_client)
    with TestClient(app) as c:
        yield c


MODELS = __import__("pathlib").Path(__file__).resolve().parents[2] / "models"


@pytest.fixture(scope="session")
def real_speech():
    """A real spoken sentence (Piper), resampled to 16 kHz float32."""
    import numpy as np

    from jarvis.voice.tts import TextToSpeech

    tts = TextToSpeech(MODELS, "en_GB-alan-medium")
    voice = tts.resolve(None)
    rate = tts.sample_rate(voice)
    pcm = b"".join(tts.synthesize("Hey Jarvis, remind me to call my mother tomorrow.", voice))
    a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    n = int(len(a) * 16000 / rate)
    return np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
