"""Voice-activity detection and utterance segmentation.

``SileroVAD`` runs the Silero model that ships with faster-whisper in
streaming mode (its recurrent state is carried between 32 ms frames), so no
extra dependency is needed. ``Segmenter`` is pure logic on top of a
probability stream: it decides when an utterance starts and ends.
"""

from __future__ import annotations

import os
from collections import deque
from dataclasses import dataclass
from typing import Protocol

import numpy as np

SAMPLE_RATE = 16_000
FRAME = 512                     # samples per VAD frame (32 ms at 16 kHz)
FRAME_MS = FRAME * 1000 // SAMPLE_RATE
_CONTEXT = 64


class VADModel(Protocol):
    def prob(self, frame: np.ndarray) -> float: ...
    def reset(self) -> None: ...


class SileroVAD:
    """Streaming Silero VAD v6 (ONNX) — one 512-sample float32 frame per call."""

    def __init__(self, model_path: str | None = None):
        import onnxruntime

        if model_path is None:
            import faster_whisper

            model_path = os.path.join(os.path.dirname(faster_whisper.__file__), "assets", "silero_vad_v6.onnx")
        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 4
        self._session = onnxruntime.InferenceSession(model_path, providers=["CPUExecutionProvider"], sess_options=opts)
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._ctx = np.zeros(_CONTEXT, dtype=np.float32)

    def prob(self, frame: np.ndarray) -> float:
        x = np.concatenate([self._ctx, frame.astype(np.float32, copy=False)])[None, :]
        out, self._h, self._c = self._session.run(None, {"input": x, "h": self._h, "c": self._c})
        self._ctx = frame[-_CONTEXT:].astype(np.float32, copy=True)
        return float(np.asarray(out).reshape(-1)[0])


@dataclass
class SegmenterConfig:
    on_threshold: float = 0.5        # probability that counts as speech
    off_threshold: float = 0.35      # probability below which counts as silence
    min_speech_ms: int = 128         # speech needed to declare a start
    strict_on_threshold: float = 0.65  # while JARVIS is talking (echo resistance)
    strict_min_speech_ms: int = 256
    end_silence_ms: int = 700        # pause that ends an utterance
    preroll_ms: int = 320            # audio kept from before the start
    max_utterance_ms: int = 30_000


@dataclass
class SegmentEvent:
    kind: str                         # "start" | "end"
    audio: np.ndarray | None = None   # float32 utterance on "end"
    reason: str = ""                  # "silence" | "max_length"
    tail_dropped: int = 0             # trailing silent frames not included in audio


class Segmenter:
    def __init__(self, config: SegmenterConfig | None = None):
        self.cfg = config or SegmenterConfig()
        self.strict = False
        self.in_speech = False
        self._preroll: deque[np.ndarray] = deque(maxlen=max(1, self.cfg.preroll_ms // FRAME_MS))
        self._pending: list[np.ndarray] = []   # frames while a start is being confirmed
        self._utt: list[np.ndarray] = []
        self._speech_run = 0
        self._silence_run = 0

    def reset(self) -> None:
        self.in_speech = False
        self._preroll.clear()
        self._pending.clear()
        self._utt.clear()
        self._speech_run = self._silence_run = 0

    def utterance_audio(self) -> np.ndarray:
        return np.concatenate(self._utt) if self._utt else np.zeros(0, dtype=np.float32)

    def push(self, frame: np.ndarray, prob: float) -> SegmentEvent | None:
        cfg = self.cfg
        if not self.in_speech:
            on = cfg.strict_on_threshold if self.strict else cfg.on_threshold
            need = (cfg.strict_min_speech_ms if self.strict else cfg.min_speech_ms) // FRAME_MS
            if prob >= on:
                self._speech_run += 1
                self._pending.append(frame)
                if self._speech_run >= max(1, need):
                    self.in_speech = True
                    self._utt = [*self._preroll, *self._pending]
                    self._preroll.clear()
                    self._pending.clear()
                    self._silence_run = 0
                    return SegmentEvent("start")
            else:
                # not confirmed: pending frames fall back into the pre-roll
                for f in self._pending:
                    self._preroll.append(f)
                self._pending.clear()
                self._speech_run = 0
                self._preroll.append(frame)
            return None

        self._utt.append(frame)
        self._silence_run = self._silence_run + 1 if prob < cfg.off_threshold else 0
        length_ms = len(self._utt) * FRAME_MS
        reason = ""
        if self._silence_run * FRAME_MS >= cfg.end_silence_ms:
            reason = "silence"
        elif length_ms >= cfg.max_utterance_ms:
            reason = "max_length"
        if not reason:
            return None
        # Keep ~200 ms of the trailing silence; drop the rest.
        keep_tail = max(0, self._silence_run - 200 // FRAME_MS) if reason == "silence" else 0
        frames = self._utt[: len(self._utt) - keep_tail] if keep_tail else self._utt
        audio = np.concatenate(frames)
        self.in_speech = False
        self._utt = []
        self._speech_run = self._silence_run = 0
        return SegmentEvent("end", audio, reason, keep_tail)
