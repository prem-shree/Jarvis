"""User-adjustable voice preferences, persisted in SQLite."""

from __future__ import annotations

from pydantic import BaseModel, Field

SETTINGS_KEY = "voice_prefs"


class VoicePrefs(BaseModel):
    voice: str = ""                       # Piper voice id; "" = server default
    speed: float = Field(1.0, ge=0.5, le=2.0)
    volume: float = Field(0.9, ge=0.0, le=1.0)
    mic_device_id: str = ""               # browser deviceId; "" = system default
    speak_replies: bool = True            # speak replies to spoken requests
    speak_typed: bool = False             # also speak replies to typed messages
    end_silence_ms: int = Field(700, ge=300, le=2500)  # pause that ends an utterance
    retain_audio: bool = False            # keep WAV copies of utterances (opt-in)


class VoicePrefsPatch(BaseModel):
    """Partial update: only the fields provided change."""

    voice: str | None = None
    speed: float | None = Field(None, ge=0.5, le=2.0)
    volume: float | None = Field(None, ge=0.0, le=1.0)
    mic_device_id: str | None = Field(None, max_length=512)
    speak_replies: bool | None = None
    speak_typed: bool | None = None
    end_silence_ms: int | None = Field(None, ge=300, le=2500)
    retain_audio: bool | None = None
