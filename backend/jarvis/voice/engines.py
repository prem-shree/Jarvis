"""Shared voice engines and preferences (one instance per backend process).

Models load lazily: the backend starts instantly and works for text even
when no speech models are installed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from jarvis.config import Settings
from jarvis.voice.prefs import SETTINGS_KEY, VoicePrefs, VoicePrefsPatch
from jarvis.voice.stt import SpeechToText
from jarvis.voice.tts import TextToSpeech, TTSUnavailable
from jarvis.voice.vad import SileroVAD, VADModel
from jarvis.voice.wakeword import WakeWordEngine, model_label, sensitivity_to_threshold


class VoiceEngines:
    def __init__(self, settings: Settings, stt: Any | None = None, tts: Any | None = None,
                 vad_factory: Callable[[], VADModel] | None = None, wake: Any | None = None):
        self.settings = settings
        self.stt = stt or SpeechToText(settings.models_dir, settings.stt_model, settings.stt_device,
                                       settings.stt_compute_type, settings.stt_language,
                                       gpu_model=settings.stt_gpu_model)
        self.tts = tts or TextToSpeech(settings.models_dir, settings.tts_default_voice)
        self.vad_factory = vad_factory or SileroVAD
        self.wake = wake or WakeWordEngine(settings.models_dir)
        self.prefs = VoicePrefs()

    async def load_prefs(self, db) -> None:
        stored = await db.get_setting(SETTINGS_KEY, {})
        try:
            self.prefs = VoicePrefs(**(stored or {}))
        except ValueError:
            self.prefs = VoicePrefs()

    async def update_prefs(self, db, patch: VoicePrefsPatch) -> VoicePrefs:
        changes = patch.model_dump(exclude_none=True)
        if "voice" in changes and changes["voice"]:
            installed = {v["id"] for v in await asyncio.to_thread(self.tts.list_voices)}
            if changes["voice"] not in installed:
                raise ValueError(f"Voice '{changes['voice']}' is not installed")
        if "wake_model" in changes and not self.wake.has_model(changes["wake_model"]):
            raise ValueError(f"Wake word model '{changes['wake_model']}' is not installed")
        self.prefs = self.prefs.model_copy(update=changes)
        await db.set_setting(SETTINGS_KEY, self.prefs.model_dump())
        return self.prefs

    def active_voice(self) -> str:
        return self.tts.resolve(self.prefs.voice or None)

    def status(self) -> dict:
        voices = self.tts.list_voices()
        try:
            voice = self.active_voice()
        except TTSUnavailable:
            voice = None
        return {
            "stt": {
                "model": self.stt.model_name,
                "installed": self.stt.available,
                "loaded": self.stt.loaded,
                "error": self.stt.error,
                "device": getattr(self.stt, "device", None) if self.stt.loaded else None,
                "compute_type": getattr(self.stt, "compute_type", None) if self.stt.loaded else None,
                "requested_device": getattr(self.stt, "requested_device", None),
                "device_note": getattr(self.stt, "device_note", None),
            },
            "tts": {
                "installed": bool(voices),
                "voices": voices,
                "active_voice": voice,
            },
            "wake": {
                "installed": self.wake.available,
                "models": self.wake.list_models(),
                "active_model": self.prefs.wake_model,
                "active_label": model_label(self.prefs.wake_model),
                "threshold": sensitivity_to_threshold(self.prefs.wake_sensitivity),
            },
            "models_dir": str(self.settings.models_dir),
            "local_only": True,
        }
