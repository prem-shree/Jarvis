"""Local text-to-speech with Piper."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator
from pathlib import Path

log = logging.getLogger("jarvis.tts")


class TTSUnavailable(RuntimeError):
    """Synthesis can't be used; the message is safe to show."""


def _describe(voice_id: str, cfg: dict) -> dict:
    lang = cfg.get("language", {})
    parts = voice_id.split("-")
    name = parts[1].replace("_", " ").title() if len(parts) >= 3 else voice_id
    return {
        "id": voice_id,
        "name": name,
        "language": lang.get("name_english") or lang.get("code") or parts[0],
        "region": lang.get("country_english", ""),
        "quality": cfg.get("audio", {}).get("quality") or (parts[-1] if len(parts) >= 3 else ""),
        "sample_rate": cfg.get("audio", {}).get("sample_rate", 22050),
    }


class TextToSpeech:
    def __init__(self, models_dir: Path, default_voice: str):
        self.voice_dir = Path(models_dir) / "piper"
        self.default_voice = default_voice
        self._voices: dict[str, object] = {}
        self._lock = threading.Lock()

    def list_voices(self) -> list[dict]:
        voices = []
        if self.voice_dir.is_dir():
            for onnx in sorted(self.voice_dir.glob("*.onnx")):
                cfg_path = onnx.with_name(onnx.name + ".json")
                if not cfg_path.exists():
                    continue
                try:
                    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                voices.append(_describe(onnx.stem, cfg))
        return voices

    def resolve(self, voice_id: str | None) -> str:
        """The requested voice if installed, else the default, else any installed voice."""
        installed = {v["id"] for v in self.list_voices()}
        for candidate in (voice_id, self.default_voice):
            if candidate and candidate in installed:
                return candidate
        if installed:
            return sorted(installed)[0]
        raise TTSUnavailable(
            f"No Piper voices installed in {self.voice_dir}. Run: python scripts/download_models.py"
        )

    def _load(self, voice_id: str):
        with self._lock:
            voice = self._voices.get(voice_id)
            if voice is None:
                try:
                    from piper_tts import PiperVoice
                except ImportError as exc:
                    raise TTSUnavailable("Piper is not installed (pip install piper-tts).") from exc
                path = self.voice_dir / f"{voice_id}.onnx"
                try:
                    voice = PiperVoice.load(path)
                except Exception as exc:
                    log.exception("Piper load failed")
                    raise TTSUnavailable(f"Couldn't load voice '{voice_id}': {exc}") from exc
                self._voices[voice_id] = voice
                log.info("Loaded Piper voice %s", voice_id)
            return voice

    def sample_rate(self, voice_id: str) -> int:
        return int(self._load(voice_id).config.sample_rate)

    def synthesize(self, text: str, voice_id: str, speed: float = 1.0) -> Iterator[bytes]:
        """Yield 16-bit mono PCM chunks (one per sentence). Blocking."""
        from piper_tts import SynthesisConfig

        voice = self._load(voice_id)
        cfg = SynthesisConfig(length_scale=1.0 / max(0.5, min(2.0, speed)))
        for chunk in voice.synthesize(text, cfg):
            yield chunk.audio_int16_bytes
