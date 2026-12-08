"""Local speech-to-text with faster-whisper (CTranslate2)."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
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


@dataclass
class Transcription:
    """A transcript with Whisper's own confidence figures, per segment."""
    text: str
    segments: list[dict[str, float]] = field(default_factory=list)   # avg_logprob, no_speech_prob, compression_ratio


class SpeechToText:
    def __init__(self, models_dir: Path, model: str, device: str = "auto",
                 compute_type: str = "auto", language: str | None = "en", gpu_model: str = ""):
        self.models_dir = Path(models_dir)
        self.model_name = model
        self.model_path = self.models_dir / "whisper" / model
        self.gpu_model = gpu_model           # used instead when the GPU works and it is installed
        self.requested_device = device       # cpu | cuda | auto
        self.requested_compute = compute_type
        self.device = "cpu"                  # what is actually used, once loaded
        self.compute_type = "int8"
        self.device_note: str | None = None  # why the GPU isn't used, if it isn't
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
            self.device, self.compute_type, self.device_note = self._choose_device()
            self._maybe_use_gpu_model()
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

    def _maybe_use_gpu_model(self) -> None:
        """On a working GPU, a larger model is markedly more accurate and still fast."""
        if self.device != "cuda" or not self.gpu_model or self.gpu_model == self.model_name:
            return
        path = self.models_dir / "whisper" / self.gpu_model
        if not (path / "model.bin").exists():
            log.info("GPU in use; %s is not downloaded, so %s is used", self.gpu_model, self.model_name)
            return
        log.info("GPU in use: switching speech recognition from %s to %s", self.model_name, self.gpu_model)
        self.model_name, self.model_path = self.gpu_model, path

    def _choose_device(self) -> tuple[str, str, str | None]:
        """Pick cuda or cpu. The GPU is used only after a crash-safe self-test."""
        want = (self.requested_device or "auto").lower()

        def compute(device: str) -> str:
            ct = (self.requested_compute or "auto").lower()
            if ct == "auto":
                return "float16" if device == "cuda" else "int8"
            return ct

        if want == "cpu":
            return "cpu", compute("cpu"), None
        from jarvis.voice import gpu

        if gpu.cuda_device_count() == 0:
            note = "No usable NVIDIA GPU found (driver missing or no CUDA device); using the CPU."
            if want == "cuda":
                log.warning(note)
            return "cpu", compute("cpu"), note
        result = gpu.probe(self.model_path, compute("cuda"))
        if result.ok:
            log.info("GPU self-test passed in %.1fs", result.seconds)
            return "cuda", compute("cuda"), None
        note = (f"GPU found but Whisper couldn't run on it, so the CPU is used. {result.detail}. "
                "Install cuBLAS with: pip install -r backend/requirements-gpu.txt")
        log.warning(note)
        return "cpu", compute("cpu"), note

    def transcribe_detailed(self, audio: np.ndarray, temperature: float = 0.0) -> Transcription:
        """Transcribe with confidence figures (blocking).

        temperature 0 decodes with beam search (beam 5). Above 0, faster-whisper
        samples instead (it uses beam search only at temperature 0), keeping the
        best of 5 candidates: that is the independent second decode used to
        check a spoken confirmation. Nothing is filtered out here.
        """
        if len(audio) < 16_000 * 0.25:
            return Transcription("")
        self.load()
        with self._run_lock:
            segments, _info = self._model.transcribe(
                audio.astype(np.float32, copy=False),
                language=self.language,
                beam_size=5,
                best_of=5,
                temperature=temperature,
                vad_filter=False,
                condition_on_previous_text=False,
                without_timestamps=True,
            )
            segs = list(segments)
        return Transcription(
            " ".join(s.text.strip() for s in segs).strip(),
            [{"avg_logprob": float(s.avg_logprob), "no_speech_prob": float(s.no_speech_prob),
              "compression_ratio": float(s.compression_ratio)} for s in segs])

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
