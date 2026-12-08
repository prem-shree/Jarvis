from pathlib import Path

import numpy as np
import pytest

from jarvis.voice.vad import FRAME, FRAME_MS, Segmenter, SegmenterConfig

MODELS = Path(__file__).resolve().parents[2] / "models"


def run(seg, probs):
    events = []
    for i, p in enumerate(probs):
        frame = np.full(FRAME, i, dtype=np.float32)  # frame index encoded in the samples
        e = seg.push(frame, p)
        if e:
            events.append((i, e))
    return events


def test_start_needs_min_speech_and_end_needs_silence():
    seg = Segmenter(SegmenterConfig(min_speech_ms=96, end_silence_ms=320, preroll_ms=128))
    probs = [0.0] * 10 + [0.9] * 20 + [0.0] * 15
    events = run(seg, probs)
    assert [(i, e.kind) for i, e in events] == [(12, "start"), (39, "end")]
    audio = events[1][1].audio
    first_frame = int(audio[0])
    assert first_frame == 6  # 4 frames of pre-roll before speech began at frame 10
    assert events[1][1].reason == "silence"


def test_short_blips_do_not_start_speech():
    seg = Segmenter(SegmenterConfig(min_speech_ms=128))
    assert run(seg, [0.9, 0.9, 0.0, 0.9, 0.0] * 10) == []


def test_strict_mode_needs_more_confidence_and_duration():
    cfg = SegmenterConfig(min_speech_ms=64, strict_min_speech_ms=256, strict_on_threshold=0.7)
    seg = Segmenter(cfg)
    seg.strict = True
    assert run(seg, [0.6] * 20) == []                    # below strict threshold
    events = run(seg, [0.9] * 20)
    assert events and events[0][0] == 256 // FRAME_MS - 1


def test_max_length_forces_end():
    seg = Segmenter(SegmenterConfig(min_speech_ms=32, max_utterance_ms=FRAME_MS * 10))
    events = run(seg, [0.9] * 30)
    kinds = [e.kind for _, e in events]
    assert kinds[:3] == ["start", "end", "start"] and kinds.count("end") >= 2
    assert events[1][1].reason == "max_length"


def test_brief_pause_does_not_end_utterance():
    seg = Segmenter(SegmenterConfig(min_speech_ms=32, end_silence_ms=640))
    probs = [0.9] * 10 + [0.0] * 10 + [0.9] * 10 + [0.0] * 25
    kinds = [e.kind for _, e in run(seg, probs)]
    assert kinds == ["start", "end"]


@pytest.mark.skipif(not (MODELS / "piper" / "en_GB-alan-medium.onnx").exists(), reason="speech models not downloaded")
def test_silero_detects_real_speech_and_ignores_silence(real_speech):
    from jarvis.voice.vad import SileroVAD

    vad = SileroVAD()
    seg = Segmenter()
    audio = np.concatenate([np.zeros(16000, np.float32), real_speech, np.zeros(24000, np.float32)])
    events = []
    for i in range(0, len(audio) - FRAME + 1, FRAME):
        e = seg.push(audio[i:i + FRAME], vad.prob(audio[i:i + FRAME]))
        if e:
            events.append((i / 16000, e))
    assert [e.kind for _, e in events] == ["start", "end"]
    assert 0.9 < events[0][0] < 1.6
    vad.reset()
    noise = (np.random.default_rng(0).standard_normal(32000) * 0.005).astype(np.float32)
    assert max(vad.prob(noise[i:i + FRAME]) for i in range(0, 32000 - FRAME, FRAME)) < 0.5
