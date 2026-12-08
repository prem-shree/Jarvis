"""Lightweight stand-ins for the speech engines (fast, deterministic)."""

from __future__ import annotations

import numpy as np

from jarvis.voice.stt import STTUnavailable
from jarvis.voice.tts import TTSUnavailable

LOUD = 0.3


def pcm(seconds: float, loud: bool) -> bytes:
    n = int(16000 * seconds)
    x = (np.sin(np.arange(n) * 0.2) * (LOUD if loud else 0.0)).astype(np.float32)
    return (x * 32767).astype("<i2").tobytes()


def frames(data: bytes, size: int = 1024):
    for i in range(0, len(data), size):
        yield data[i:i + size]


class FakeVAD:
    """Probability = loudness: amplitude above 0.05 counts as speech.

    A constant level (``wake_pcm``) is a signal for the fake wake-word
    detector only, never speech.
    """

    def prob(self, frame):
        if float(np.ptp(frame)) < 1e-6:
            return 0.02
        return 0.95 if float(np.abs(frame).max()) > 0.05 else 0.02

    def reset(self):
        pass


class FakeSTT:
    model_name = "fake"

    def __init__(self, text="what time is it", available=True):
        self.text = text
        self.detailed = []
        self.available = available
        self.loaded = False
        self.error = None
        self.calls = []

    def load(self):
        if not self.available:
            self.error = "Speech recognition model 'fake' is not installed. Run: python scripts/download_models.py"
            raise STTUnavailable(self.error)
        self.loaded = True

    def transcribe(self, audio, final=True):
        self.load()
        self.calls.append((len(audio), final))
        return self.text

    # Spoken-confirmation decodes: scripted per call, else `text` with good confidence.
    detailed: list = []
    detailed_gate = None             # a threading.Event to hold a decode (close-while-transcribing tests)

    def transcribe_detailed(self, audio, temperature=0.0):
        from jarvis.voice.stt import Transcription

        if self.detailed_gate is not None:
            self.detailed_gate.wait(10)
        self.calls.append((len(audio), f"detailed@{temperature}"))
        if self.detailed:
            item = self.detailed.pop(0)
            if isinstance(item, str):
                item = (item, -0.1, 0.02)
            text, lp, ns = item
        else:
            text, lp, ns = self.text, -0.1, 0.02
        return Transcription(text, [{"avg_logprob": lp, "no_speech_prob": ns, "compression_ratio": 1.0}]
                             if text else [])


class FakeTTS:
    def __init__(self, voices=("en_GB-alan-medium", "en_US-ryan-high"), fail=False):
        self.voices = list(voices)
        self.fail = fail
        self.spoken = []

    def list_voices(self):
        return [{"id": v, "name": v, "language": "English", "region": "", "quality": "medium",
                 "sample_rate": 22050} for v in self.voices]

    def resolve(self, voice_id):
        if not self.voices:
            raise TTSUnavailable("No Piper voices installed.")
        return voice_id if voice_id in self.voices else self.voices[0]

    def sample_rate(self, voice_id):
        if self.fail:
            raise TTSUnavailable("Couldn't load voice")
        return 22050

    def synthesize(self, text, voice_id, speed=1.0):
        self.spoken.append((text, voice_id, speed))
        yield b"\x01\x00" * 2205  # 0.1 s of audio


def seed_prefs(settings, **prefs) -> None:
    """Store voice preferences before the app starts (merged with any saved)."""
    from jarvis.storage.db import Database
    from jarvis.voice.prefs import SETTINGS_KEY

    db = Database(settings.db_path)
    db.set_setting(SETTINGS_KEY, {**(db.get_setting(SETTINGS_KEY, {}) or {}), **prefs})


def wake_pcm(seconds: float = 0.4, score: float = 1.0) -> bytes:
    """Audio the FakeWakeEngine scores at `score` (a constant level)."""
    n = int(16000 * seconds)
    return np.full(n, int(score * 30000), dtype="<i2").tobytes()


class FakeWakeDetector:
    def __init__(self, engine, model_id):
        self.engine = engine
        self.model_id = model_id
        self._pending = np.zeros(0, dtype=np.int16)
        self.resets = 0

    def reset(self):
        self.resets += 1

    def process(self, pcm16):
        self.engine.samples_seen += len(pcm16)
        buf = np.concatenate([self._pending, pcm16])
        n = (len(buf) // 1280) * 1280
        scores = []
        for i in range(0, n, 1280):
            chunk = buf[i:i + 1280]
            constant = int(chunk.min()) == int(chunk.max()) and chunk[0] > 0
            scores.append(float(chunk[0]) / 30000 if constant else 0.0)
        self._pending = buf[n:]
        return scores


class FakeWakeEngine:
    def __init__(self, models=("hey_jarvis_v0.1", "alexa_v0.1"), installed=True):
        self.models = list(models)
        self.installed = installed
        self.detectors = []
        self.samples_seen = 0

    def list_models(self):
        from jarvis.voice.wakeword import BUILTIN_LABELS, model_label

        return [{"id": m, "label": model_label(m), "builtin": m in BUILTIN_LABELS} for m in self.models] \
            if self.installed else []

    @property
    def available(self):
        return self.installed and bool(self.models)

    features_installed = available

    def has_model(self, model_id):
        return self.installed and model_id in self.models

    def detector(self, model_id):
        from jarvis.voice.wakeword import WakeWordUnavailable

        if not self.has_model(model_id):
            raise WakeWordUnavailable(f"Wake-word model '{model_id}' is not installed. "
                                      "Run: python scripts/download_models.py")
        det = FakeWakeDetector(self, model_id)
        self.detectors.append(det)
        return det
