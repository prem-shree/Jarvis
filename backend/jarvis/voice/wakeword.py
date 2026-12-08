"""Offline wake-word detection ("Hey JARVIS").

Uses openWakeWord's pretrained models (melspectrogram -> Google speech
embedding -> small per-phrase classifier), run directly with onnxruntime,
which faster-whisper already installs. This mirrors openWakeWord 0.6's
streaming feature pipeline exactly (verified against the reference package
in tests) without its heavier dependencies (scipy, scikit-learn, tflite).

Audio never leaves this module: it is turned into features, scored, and
dropped. Cost: three tiny ONNX runs every 80 ms on one CPU thread.
"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("jarvis.wakeword")

CHUNK = 1280                 # 80 ms at 16 kHz: one detector step
MEL_CONTEXT = 160 * 3        # extra samples the melspectrogram needs per step
MEL_WINDOW = 76              # melspectrogram frames per embedding
MEL_MAX = 10 * 97            # ~10 s of melspectrogram history
FEATURE_MAX = 120            # ~10 s of embedding history
WARMUP_STEPS = 5             # first predictions are unreliable (reference behaviour)
FEATURE_FILES = ("melspectrogram.onnx", "embedding_model.onnx")

BUILTIN_LABELS = {
    "hey_jarvis_v0.1": "Hey JARVIS",
    "alexa_v0.1": "Alexa",
    "hey_mycroft_v0.1": "Hey Mycroft",
    "hey_rhasspy_v0.1": "Hey Rhasspy",
}
_FILLER = {"hey", "hi", "hello", "ok", "okay", "yo"}
_VERSION = re.compile(r"[_-]v\d+(\.\d+)*$")


def model_label(model_id: str) -> str:
    if model_id in BUILTIN_LABELS:
        return BUILTIN_LABELS[model_id]
    return " ".join(w.capitalize() for w in re.split(r"[_\-\s]+", _VERSION.sub("", model_id)) if w)


def model_keywords(model_id: str) -> list[str]:
    """Distinctive words of the phrase ("hey_jarvis_v0.1" -> ["jarvis"])."""
    words = [w.lower() for w in re.split(r"[_\-\s]+", _VERSION.sub("", model_id)) if w]
    keep = [w for w in words if w not in _FILLER]
    return keep or words


def sensitivity_to_threshold(sensitivity: float) -> float:
    """Sensitivity 0..1 (higher = triggers more easily) -> score threshold."""
    return float(min(0.95, max(0.05, 1.0 - sensitivity)))


class WakeWordUnavailable(RuntimeError):
    """The wake-word models can't be used; the message is safe to show."""


class WakeWordEngine:
    """Shared, lazily loaded ONNX sessions (safe to use from several threads)."""

    def __init__(self, models_dir: Path):
        self.dir = Path(models_dir) / "wakeword"
        self._sessions: dict[str, object] = {}
        self._lock = threading.Lock()

    def list_models(self) -> list[dict]:
        if not self.dir.is_dir():
            return []
        skip = {Path(f).stem for f in FEATURE_FILES}
        out = []
        for path in sorted(self.dir.glob("*.onnx")):
            if path.stem in skip:
                continue
            out.append({"id": path.stem, "label": model_label(path.stem),
                        "builtin": path.stem in BUILTIN_LABELS})
        return out

    @property
    def features_installed(self) -> bool:
        return all((self.dir / f).exists() for f in FEATURE_FILES)

    @property
    def available(self) -> bool:
        return self.features_installed and bool(self.list_models())

    def has_model(self, model_id: str) -> bool:
        return any(m["id"] == model_id for m in self.list_models())

    def _session(self, name: str):
        with self._lock:
            if name not in self._sessions:
                path = self.dir / f"{name}.onnx"
                if not path.exists():
                    raise WakeWordUnavailable(
                        f"Wake-word model '{name}' is not installed (expected {path}). "
                        "Run: python scripts/download_models.py")
                import onnxruntime as ort

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 1     # keep the always-on cost to one core, briefly
                opts.inter_op_num_threads = 1
                opts.log_severity_level = 3
                try:
                    self._sessions[name] = ort.InferenceSession(
                        str(path), sess_options=opts, providers=["CPUExecutionProvider"])
                except Exception as exc:
                    raise WakeWordUnavailable(f"Couldn't load wake-word model '{name}': {exc}") from exc
            return self._sessions[name]

    def detector(self, model_id: str) -> WakeDetector:
        if not self.features_installed:
            raise WakeWordUnavailable(
                f"Wake-word feature models are not installed in {self.dir}. "
                "Run: python scripts/download_models.py")
        return WakeDetector(self._session("melspectrogram"), self._session("embedding_model"),
                            self._session(model_id), model_id)


class WakeDetector:
    """Streaming scorer for one connection: feed int16 PCM, get a score per 80 ms."""

    def __init__(self, mel, emb, model, model_id: str):
        self.model_id = model_id
        self._mel_sess = mel
        self._emb_sess = emb
        self._model = model
        self._model_input = model.get_inputs()[0].name
        self.n_features = int(model.get_inputs()[0].shape[1])
        self.reset()

    def reset(self) -> None:
        self._pending = np.zeros(0, dtype=np.int16)
        self._raw = np.zeros(0, dtype=np.int16)
        self._mel = np.ones((MEL_WINDOW, 32), dtype=np.float32)
        # Same start-up state as the reference: embeddings of low-level noise.
        noise = np.random.default_rng(0).integers(-1000, 1000, 16000 * 4).astype(np.int16)
        self._features = self._embed_clip(noise)
        self._steps = 0

    def _melspec(self, pcm: np.ndarray) -> np.ndarray:
        out = self._mel_sess.run(None, {"input": pcm.astype(np.float32)[None, :]})[0]
        return np.squeeze(out) / 10.0 + 2.0

    def _embed(self, windows: np.ndarray) -> np.ndarray:
        out = self._emb_sess.run(None, {"input_1": windows[..., None].astype(np.float32)})[0]
        return out.reshape(len(windows), -1)

    def _embed_clip(self, pcm: np.ndarray) -> np.ndarray:
        spec = self._melspec(pcm)
        windows = [spec[i:i + MEL_WINDOW] for i in range(0, len(spec), 8) if len(spec[i:i + MEL_WINDOW]) == MEL_WINDOW]
        return self._embed(np.stack(windows))

    def process(self, pcm: np.ndarray) -> list[float]:
        """Add int16 samples; returns one score (0..1) per completed 80 ms step."""
        buf = np.concatenate([self._pending, pcm.astype(np.int16, copy=False)])
        scores = []
        n = (len(buf) // CHUNK) * CHUNK
        for i in range(0, n, CHUNK):
            scores.append(self._step(buf[i:i + CHUNK]))
        self._pending = buf[n:].copy()
        return scores

    def _step(self, chunk: np.ndarray) -> float:
        self._raw = np.concatenate([self._raw, chunk])[-(CHUNK + MEL_CONTEXT):]
        self._mel = np.vstack([self._mel, self._melspec(self._raw)])[-MEL_MAX:]
        emb = self._embed(self._mel[-MEL_WINDOW:][None])
        self._features = np.vstack([self._features, emb])[-FEATURE_MAX:]
        x = self._features[-self.n_features:][None].astype(np.float32)
        score = float(np.asarray(self._model.run(None, {self._model_input: x})[0]).reshape(-1)[0])
        self._steps += 1
        return 0.0 if self._steps <= WARMUP_STEPS else score
