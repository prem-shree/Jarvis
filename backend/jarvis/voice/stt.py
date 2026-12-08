"""Local speech-to-text with faster-whisper (CTranslate2)."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("jarvis.stt")

# Phrases Whisper tends to invent from silence or noise.
_HALLUCINATIONS = {
    "", "you", "thank you", "thank you.", "thanks for watching", "thanks for watching!",
    "thank you for watching", "thank you for watching.", "bye", "bye.", ".", "...",
    "subtitles by the amara.org community",
}


class STTUnavailable(RuntimeError):
    """The speech model can't be used; the message is safe to show."""


class SpeechToText:
    def __init__(self, models_dir: Path, model: str, device: str = "cpu",
                 compute_type: str = "int8", language: str | None = "en"):
        self.model_name = model
        self.model_path = Path(models_dir) / "whisper" / model
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self._model = None
        self._load_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self.error: str | None = None

    @property
    def available(self) -> bool:
        return (self.model_path / "model.bin").exists()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        """Load the model (blocking; call from a worker thread)."""
        with self._load_lock:
            if self._model is not None:
                return
            if not self.available:
                self.error = (
                    f"Speech recognition model '{self.model_name}' is not installed "
                    f"(expected in {self.model_path}). Run: python scripts/download_models.py"
                )
                raise STTUnavailable(self.error)
            try:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(str(self.model_path), device=self.device,
                                           compute_type=self.compute_type)
                self.error = None
                log.info("Loaded Whisper model %s on %s/%s", self.model_name, self.device, self.compute_type)
            except Exception as exc:
                self.error = f"Couldn't load speech recognition model '{self.model_name}': {exc}"
                log.exception("Whisper load failed")
                raise STTUnavailable(self.error) from exc

    def transcribe(self, audio: np.ndarray, final: bool = True) -> str:
        """Transcribe 16 kHz mono float32 audio (blocking)."""
        if len(audio) < 16_000 * 0.25:
            return ""
        self.load()
        with self._run_lock:
            segments, _info = self._model.transcribe(
                audio.astype(np.float32, copy=False),
                language=self.language,
                beam_size=5 if final else 1,
                vad_filter=False,               # already segmented by our VAD
                condition_on_previous_text=False,
                without_timestamps=True,
            )
            kept = [
                s.text for s in segments
                if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)
            ]
        text = " ".join(t.strip() for t in kept).strip()
        if text.lower().strip(" !.?,") in {h.strip(" !.?,") for h in _HALLUCINATIONS}:
            return ""
        return text
