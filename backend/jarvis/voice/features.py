"""Simple signal facts about an utterance, for spoken-confirmation checks.

These are coarse heuristics (section 4.5d of the Phase 4 design). They can
reject an obvious mismatch, such as a much quieter voice across the room, but
they do NOT identify a speaker, and passing them proves nothing about who spoke.
"""

from __future__ import annotations

import numpy as np

from jarvis.voice.vad import FRAME, SAMPLE_RATE

PITCH_MIN_HZ = 70.0
PITCH_MAX_HZ = 400.0


def loudness_db(audio: np.ndarray, probs: list[float] | None = None) -> float | None:
    """RMS level in dBFS of the speech frames (VAD probability >= 0.5), or of all audio."""
    if len(audio) < FRAME:
        return None
    frames = [audio[i:i + FRAME] for i in range(0, len(audio) - FRAME + 1, FRAME)]
    if probs is not None and len(probs) >= len(frames):
        speech = [f for f, p in zip(frames, probs[-len(frames):] if len(probs) > len(frames) else probs) if p >= 0.5]
        frames = speech or frames
    x = np.concatenate(frames).astype(np.float64)
    rms = float(np.sqrt(np.mean(x * x)))
    return 20 * np.log10(rms) if rms > 1e-6 else None


PITCH_MAX_AUDIO_S = 4.0


def pitch_track(audio: np.ndarray) -> np.ndarray:
    """Fundamental frequency (Hz) of each voiced 64 ms frame (32 ms hop, autocorrelation)."""
    n = FRAME * 2
    audio = audio[: int(PITCH_MAX_AUDIO_S * SAMPLE_RATE)]
    lo, hi = int(SAMPLE_RATE / PITCH_MAX_HZ), int(SAMPLE_RATE / PITCH_MIN_HZ)
    starts = range(0, len(audio) - n + 1, FRAME)
    if not starts:
        return np.zeros(0)
    frames = np.stack([audio[i:i + n] for i in starts]).astype(np.float64)
    frames -= frames.mean(axis=1, keepdims=True)
    energy = np.einsum("ij,ij->i", frames, frames)
    spec = np.fft.rfft(frames, 2 * n, axis=1)
    ac = np.fft.irfft(spec * np.conj(spec), axis=1)[:, :n]
    seg = ac[:, lo:hi]
    lags = np.argmax(seg, axis=1) + lo
    peak = ac[np.arange(len(lags)), lags]
    with np.errstate(divide="ignore", invalid="ignore"):
        strength = np.where(energy > 0, peak / energy, 0.0)
    voiced = (energy / n >= 1e-6) & (strength >= 0.45)   # louder than ~-60 dBFS and periodic
    return (SAMPLE_RATE / lags[voiced]).astype(np.float64)


def pitch_hz(audio: np.ndarray, track: np.ndarray | None = None) -> float | None:
    """Median fundamental frequency of the voiced frames, or None (fewer than 3)."""
    f0s = pitch_track(audio) if track is None else track
    if len(f0s) < 3:
        return None
    return float(np.median(f0s))


def speech_runs(probs: list[float], on: float = 0.5, off: float = 0.35, gap_ms: int = 300) -> int:
    """Separate stretches of speech, where a pause of at least gap_ms splits them."""
    gap_frames = max(1, gap_ms * SAMPLE_RATE // 1000 // FRAME)
    runs = 0
    in_speech = False
    quiet = 0
    for p in probs:
        if p >= on:
            if not in_speech:
                runs += 1
                in_speech = True
            quiet = 0
        elif p < off and in_speech:
            quiet += 1
            if quiet >= gap_frames:
                in_speech = False
    return runs
