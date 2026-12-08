"""User-adjustable voice preferences, persisted in SQLite."""

from __future__ import annotations

from typing import Literal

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
    # Phase 3: wake word
    activation: Literal["wake_word", "manual"] = "wake_word"  # how the mic starts a request
    wake_model: str = "hey_jarvis_v0.1"   # openWakeWord model id (models/wakeword/<id>.onnx)
    wake_sensitivity: float = Field(0.5, ge=0.05, le=0.95)    # higher = triggers more easily
    followup_s: float = Field(6.0, ge=0.0, le=20.0)  # keep listening after a reply (0 = off)
    wake_chime: bool = True               # short tone when JARVIS wakes
    interrupt_on_speech: bool = True      # any speech interrupts JARVIS (else only the wake word)
    wake_autostart: bool = False          # start listening for the wake word when JARVIS opens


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
    activation: Literal["wake_word", "manual"] | None = None
    wake_model: str | None = Field(None, max_length=128)
    wake_sensitivity: float | None = Field(None, ge=0.05, le=0.95)
    followup_s: float | None = Field(None, ge=0.0, le=20.0)
    wake_chime: bool | None = None
    interrupt_on_speech: bool | None = None
    wake_autostart: bool | None = None
