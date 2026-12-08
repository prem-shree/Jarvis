"""Wake-word engine: helpers, the self-trigger guard, and the real models."""

import time
from pathlib import Path

import numpy as np
import pytest

from jarvis.config import Settings
from jarvis.voice.engines import VoiceEngines
from jarvis.voice.session import Speaker, strip_wake_phrase
from jarvis.voice.wakeword import (
    WakeWordEngine,
    WakeWordUnavailable,
    model_keywords,
    model_label,
    sensitivity_to_threshold,
)
from tests.voice_fakes import FakeSTT, FakeTTS

MODELS = Path(__file__).resolve().parents[2] / "models"
real_models = pytest.mark.skipif(
    not WakeWordEngine(MODELS).has_model("hey_jarvis_v0.1")
    or not (MODELS / "piper" / "en_GB-alan-medium.onnx").exists(),
    reason="wake-word / Piper models not downloaded (python scripts/download_models.py)",
)


def test_labels_keywords_and_threshold():
    assert model_label("hey_jarvis_v0.1") == "Hey JARVIS"
    assert model_label("ok_computer_v2") == "Ok Computer"
    assert model_keywords("hey_jarvis_v0.1") == ["jarvis"]
    assert model_keywords("ok_computer") == ["computer"]
    assert model_keywords("alexa_v0.1") == ["alexa"]
    assert sensitivity_to_threshold(0.5) == 0.5
    assert sensitivity_to_threshold(0.8) == pytest.approx(0.2)
    assert sensitivity_to_threshold(0.0) == 0.95 and sensitivity_to_threshold(1.0) == 0.05


@pytest.mark.parametrize("text, window, expected", [
    ("Hey Jarvis, what's the weather like?", 8, "What's the weather like?"),
    ("Hey, Jarvis.", 8, ""),
    ("Jervis what time is it", 8, "What time is it"),          # Whisper misspelling
    ("so anyway. Hey Jarvis, set a timer", 8, "Set a timer"),   # talk before the phrase
    ("Okay Jarvis! Lights off.", 1, "Lights off."),
    ("Tell me about Jarvis Cocker", 1, "Tell me about Jarvis Cocker"),  # not a leading phrase
    ("Hey Travis, call mum", 8, "Hey Travis, call mum"),        # different name: untouched
    ("what's on today", 8, "what's on today"),
])
def test_strip_wake_phrase(text, window, expected):
    assert strip_wake_phrase(text, ["jarvis"], window) == expected


async def test_speaker_flags_replies_that_say_the_wake_word(tmp_path):
    engines = VoiceEngines(Settings(_env_file=None, anthropic_api_key="k", models_dir=tmp_path),
                           stt=FakeSTT(), tts=FakeTTS())

    async def sink(*_):
        pass

    speaker = Speaker(engines, sink, sink)
    for text, flagged in [("I am JARVIS, at your service.", True), ("This is J.A.R.V.I.S. speaking.", True),
                          ("Travis called earlier.", False), ("All systems nominal.", False)]:
        await speaker.begin()
        speaker.feed(text)
        speaker.finish()
        assert speaker.mentions_wake is flagged, text
    await speaker.stop(notify=False)


def test_engine_lists_models_and_reports_missing_files(tmp_path):
    eng = WakeWordEngine(tmp_path)
    assert eng.list_models() == [] and not eng.available
    with pytest.raises(WakeWordUnavailable, match="download_models.py"):
        eng.detector("hey_jarvis_v0.1")
    (tmp_path / "wakeword").mkdir()
    for name in ("melspectrogram", "embedding_model", "hey_jarvis_v0.1", "my_custom_phrase"):
        (tmp_path / "wakeword" / f"{name}.onnx").write_bytes(b"")
    ids = {m["id"]: m for m in eng.list_models()}
    assert set(ids) == {"hey_jarvis_v0.1", "my_custom_phrase"}           # feature models excluded
    assert ids["my_custom_phrase"]["label"] == "My Custom Phrase" and not ids["my_custom_phrase"]["builtin"]
    with pytest.raises(WakeWordUnavailable, match="Couldn't load"):     # corrupt file, not a crash
        eng.detector("hey_jarvis_v0.1")


# ---- real models ---------------------------------------------------------

@pytest.fixture(scope="module")
def speech():
    from jarvis.voice.tts import TextToSpeech

    tts = TextToSpeech(MODELS, "en_GB-alan-medium")

    def say(text, voice="en_GB-alan-medium", speed=1.0):
        pcm = b"".join(tts.synthesize(text, voice, speed))
        a = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
        n = int(len(a) * 16000 / tts.sample_rate(voice))
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
        pad = np.zeros(16000, np.float32)
        return (np.concatenate([pad, a, pad]) * 0.8 * 32767).astype(np.int16)
    return say


def max_score(pcm, chunk=512):
    det = WakeWordEngine(MODELS).detector("hey_jarvis_v0.1")
    scores = []
    for i in range(0, len(pcm), chunk):
        scores += det.process(pcm[i:i + chunk])
    return max(scores), scores


@real_models
@pytest.mark.parametrize("voice", ["en_GB-alan-medium", "en_US-ryan-high", "en_GB-jenny_dioco-medium"])
def test_real_detector_hears_hey_jarvis(speech, voice):
    if not (MODELS / "piper" / f"{voice}.onnx").exists():
        pytest.skip(f"voice {voice} not downloaded")
    score, _ = max_score(speech("Hey Jarvis, what's the time?", voice))
    assert score > 0.5


@real_models
# Near-misses such as "Hey Travis" can fool the detector alone; they are
# rejected by the Whisper confirmation (see test_voice_real_pipeline.py).
@pytest.mark.parametrize("text", ["Hey Harvey, come here.", "Jars of jam are in the cupboard.",
                                  "I was reading about the service yesterday.", "Okay, play some music."])
def test_real_detector_ignores_other_speech(speech, text):
    score, _ = max_score(speech(text))
    assert score < 0.2


@real_models
def test_real_detector_is_chunk_size_independent_and_cheap(speech):
    pcm = speech("Hey Jarvis, are you there?")
    _, a = max_score(pcm, 512)
    _, b = max_score(pcm, 4000)
    assert np.allclose(a, b, atol=1e-6)            # same result however the audio arrives
    det = WakeWordEngine(MODELS).detector("hey_jarvis_v0.1")
    noise = (np.random.default_rng(0).standard_normal(16000 * 10) * 1000).astype(np.int16)
    t0 = time.process_time()
    det.process(noise)
    per_step_ms = (time.process_time() - t0) / 125 * 1000
    assert per_step_ms < 20, per_step_ms           # ~1.5 ms on a laptop core; budget is 80 ms
