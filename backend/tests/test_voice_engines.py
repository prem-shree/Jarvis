import json
from pathlib import Path

import numpy as np
import pytest

from jarvis.config import Settings
from jarvis.storage.db import AsyncDatabase, Database
from jarvis.voice.engines import VoiceEngines
from jarvis.voice.prefs import VoicePrefsPatch
from jarvis.voice.stt import SpeechToText, STTUnavailable
from jarvis.voice.tts import TextToSpeech, TTSUnavailable

MODELS = Path(__file__).resolve().parents[2] / "models"
HAVE_MODELS = (MODELS / "whisper" / "base.en" / "model.bin").exists() and (
    MODELS / "piper" / "en_GB-alan-medium.onnx").exists()


def test_missing_whisper_model_gives_actionable_error(tmp_path):
    stt = SpeechToText(tmp_path, "base.en")
    assert not stt.available
    with pytest.raises(STTUnavailable, match="download_models.py"):
        stt.load()
    assert "not installed" in stt.error


def test_short_audio_is_not_transcribed(tmp_path):
    # Below 0.25 s nothing is sent to the model (it isn't even loaded).
    assert SpeechToText(tmp_path, "base.en").transcribe(np.zeros(1000, np.float32)) == ""


def test_no_voices_installed(tmp_path):
    tts = TextToSpeech(tmp_path, "en_GB-alan-medium")
    assert tts.list_voices() == []
    with pytest.raises(TTSUnavailable, match="download_models.py"):
        tts.resolve(None)


def test_voice_listing_and_resolution(tmp_path):
    d = tmp_path / "piper"
    d.mkdir()
    for vid in ("en_GB-alan-medium", "en_US-ryan-high"):
        (d / f"{vid}.onnx").write_bytes(b"x")
        (d / f"{vid}.onnx.json").write_text(json.dumps({
            "audio": {"sample_rate": 22050, "quality": vid.split("-")[-1]},
            "language": {"code": vid.split("-")[0], "name_english": "English"}}))
    (d / "orphan.onnx").write_bytes(b"x")  # no config: ignored
    tts = TextToSpeech(tmp_path, "en_GB-alan-medium")
    assert [v["id"] for v in tts.list_voices()] == ["en_GB-alan-medium", "en_US-ryan-high"]
    assert tts.list_voices()[0]["name"] == "Alan"
    assert tts.resolve("en_US-ryan-high") == "en_US-ryan-high"
    assert tts.resolve("nope") == "en_GB-alan-medium"


def test_broken_voice_file_raises_tts_unavailable(tmp_path):
    d = tmp_path / "piper"
    d.mkdir()
    (d / "en_GB-alan-medium.onnx").write_bytes(b"not a model")
    (d / "en_GB-alan-medium.onnx.json").write_text("{}")
    with pytest.raises(TTSUnavailable, match="Couldn't load voice"):
        TextToSpeech(tmp_path, "en_GB-alan-medium").sample_rate("en_GB-alan-medium")


async def test_prefs_persist_and_validate(tmp_path):
    from tests.voice_fakes import FakeSTT, FakeTTS

    db = AsyncDatabase(Database(tmp_path / "p.db"))
    settings = Settings(_env_file=None, db_path=tmp_path / "p.db")
    eng = VoiceEngines(settings, stt=FakeSTT(), tts=FakeTTS())
    await eng.load_prefs(db)
    assert eng.prefs.speed == 1.0 and eng.prefs.retain_audio is False
    await eng.update_prefs(db, VoicePrefsPatch(voice="en_US-ryan-high", speed=1.3, volume=0.4))
    with pytest.raises(ValueError, match="not installed"):
        await eng.update_prefs(db, VoicePrefsPatch(voice="missing-voice"))

    eng2 = VoiceEngines(settings, stt=FakeSTT(), tts=FakeTTS())
    await eng2.load_prefs(db)
    assert (eng2.prefs.voice, eng2.prefs.speed, eng2.prefs.volume) == ("en_US-ryan-high", 1.3, 0.4)
    assert eng2.active_voice() == "en_US-ryan-high"


@pytest.mark.skipif(not HAVE_MODELS, reason="speech models not downloaded")
def test_real_whisper_transcribes_real_speech(real_speech):
    stt = SpeechToText(MODELS, "base.en")
    text = stt.transcribe(real_speech).lower()
    assert "remind me to call my mother tomorrow" in text
    assert stt.transcribe(np.zeros(32000, np.float32)) == ""


@pytest.mark.skipif(not HAVE_MODELS, reason="speech models not downloaded")
def test_real_piper_speed_changes_duration():
    tts = TextToSpeech(MODELS, "en_GB-alan-medium")
    v = tts.resolve(None)
    normal = sum(len(c) for c in tts.synthesize("This is a speed test of the voice.", v, 1.0))
    fast = sum(len(c) for c in tts.synthesize("This is a speed test of the voice.", v, 1.6))
    assert fast < normal * 0.8
    assert tts.sample_rate(v) == 22050


def test_whisper_is_preloaded_in_background_at_startup(settings):
    from fastapi.testclient import TestClient

    from jarvis.main import create_app
    from jarvis.voice.engines import VoiceEngines
    from tests.fakes import FakeClient
    from tests.voice_fakes import FakeSTT, FakeTTS

    import time
    settings.stt_preload = True
    stt = FakeSTT()
    engines = VoiceEngines(settings, stt=stt, tts=FakeTTS())
    with TestClient(create_app(settings, llm_client=FakeClient(), voice_engines=engines)):
        for _ in range(50):
            if stt.loaded:
                break
            time.sleep(0.02)
        assert stt.loaded and stt.calls == []    # loaded, nothing transcribed, no mic


def test_preload_can_be_disabled_and_missing_model_is_harmless(settings):
    from fastapi.testclient import TestClient

    from jarvis.main import create_app
    from jarvis.voice.engines import VoiceEngines
    from tests.fakes import FakeClient
    from tests.voice_fakes import FakeSTT, FakeTTS

    stt = FakeSTT()
    with TestClient(create_app(settings, llm_client=FakeClient(),
                               voice_engines=VoiceEngines(settings, stt=stt, tts=FakeTTS()))) as c:
        assert c.get("/api/health").status_code == 200
    assert not stt.loaded
    settings.stt_preload = True
    gone = FakeSTT(available=False)
    with TestClient(create_app(settings, llm_client=FakeClient(),
                               voice_engines=VoiceEngines(settings, stt=gone, tts=FakeTTS()))) as c:
        assert c.get("/api/health").status_code == 200
