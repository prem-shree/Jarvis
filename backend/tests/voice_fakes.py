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
    """Probability = loudness: amplitude above 0.05 counts as speech."""

    def prob(self, frame):
        return 0.95 if float(np.abs(frame).max()) > 0.05 else 0.02

    def reset(self):
        pass


class FakeSTT:
    model_name = "fake"

    def __init__(self, text="what time is it", available=True):
        self.text = text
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
