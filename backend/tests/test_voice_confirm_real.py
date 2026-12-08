"""Milestone 2b: spoken confirmation through the REAL speech pipeline
(Silero VAD, Whisper, Piper), with recorded-style fixtures for a second
person, TV audio and JARVIS's own echo (section 9 of the design).

"You" are one Piper voice; other people and the TV are other voices, mixed
in at different levels and times. Only the LLM is faked. Skipped when the
speech models aren't downloaded.

These are synthetic fixtures, not recordings of your room: they show the
checks working on real recognition output, not how they behave with your
voice, your microphone and your TV. That is a hardware validation item.
"""

import json
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from jarvis.config import Settings
from jarvis.main import create_app
from tests.fakes import FakeClient
from tests.voice_fakes import seed_prefs

MODELS = Path(__file__).resolve().parents[2] / "models"
pytestmark = pytest.mark.skipif(
    not ((MODELS / "whisper" / "base.en" / "model.bin").exists()
         and (MODELS / "piper" / "en_GB-jenny_dioco-medium.onnx").exists()
         and (MODELS / "piper" / "en_US-ryan-high.onnx").exists()),
    reason="speech models not downloaded",
)

YOU = "en_GB-alan-medium"
OTHER = "en_GB-jenny_dioco-medium"
OTHER_MALE = "en_US-ryan-high"
SR = 16000


@pytest.fixture(scope="module")
def voices():
    from jarvis.voice.tts import TextToSpeech

    tts = TextToSpeech(MODELS, YOU)
    cache = {}

    def say(voice, text, amp=0.3):
        key = (voice, text)
        if key not in cache:
            v = tts.resolve(voice)
            rate = tts.sample_rate(v)
            a = np.frombuffer(b"".join(tts.synthesize(text, v)), np.int16).astype(np.float32) / 32768
            a = np.interp(np.linspace(0, len(a) - 1, int(len(a) * SR / rate)), np.arange(len(a)), a)
            cache[key] = (a / np.abs(a).max()).astype(np.float32)
        return cache[key] * amp
    return say


def sil(s):
    return np.zeros(int(SR * s), np.float32)


def tv(signal, amp=0.1, seed=1):
    """A TV-like version: band-limited (300-3400 Hz), quieter, with a noise bed."""
    spec = np.fft.rfft(signal)
    f = np.fft.rfftfreq(len(signal), 1 / SR)
    spec[(f < 300) | (f > 3400)] = 0
    x = np.fft.irfft(spec, len(signal))
    x = x / (np.abs(x).max() + 1e-9) * amp
    return (x + np.random.default_rng(seed).normal(0, 0.004, len(x))).astype(np.float32)


def mix(*parts):
    """parts: (start_seconds, audio). Returns their sum."""
    end = max(int(s * SR) + len(a) for s, a in parts)
    out = np.zeros(end, np.float32)
    for s, a in parts:
        i = int(s * SR)
        out[i:i + len(a)] += a
    return np.clip(out, -1, 1)


def receive(ws):
    m = ws.receive()
    return {"type": "_audio", "bytes": m["bytes"]} if m.get("bytes") is not None else json.loads(m["text"])


def until(ws, pred, limit=4000):
    seen = []
    for _ in range(limit):
        m = receive(ws)
        seen.append(m)
        assert m["type"] != "voice_error", m
        if pred(m):
            return m, seen
    raise AssertionError("condition never met")


def send(ws, audio):
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    for i in range(0, len(pcm), 1024):
        ws.send_bytes(pcm[i:i + 1024])


def scenario(tmp_path, voices, after_window, *, echo_prompt=False, flush=4.0):
    """You ask (by voice) to forget Priya; then `after_window` is what the
    microphone hears once the prompt has finished. Returns (deleted, events)."""
    settings = Settings(_env_file=None, anthropic_api_key="k", db_path=tmp_path / "j.db",
                        frontend_dist=tmp_path / "none", models_dir=MODELS, recordings_dir=tmp_path / "rec")
    seed_prefs(settings, activation="manual")
    llm = FakeClient().script(tool_calls=[("forget", {"ids": [], "about": "Priya"})]).script("On your screen.")
    client = TestClient(create_app(settings, llm_client=llm))
    with client, client.websocket_connect("/ws") as ws:
        client.put("/api/memory/settings", json={"enabled": True, "voice_confirm_deletions": True,
                                                 "voice_confirm_acknowledged": True})
        for i in range(3):
            client.post("/api/memory", json={"content": f"Priya fact {i}.", "subject": "Priya"})
        receive(ws)
        ws.send_json({"type": "voice_start", "sample_rate": 16000})
        until(ws, lambda m: m["type"] == "voice_state" and m["listening"])
        send(ws, np.concatenate([sil(0.6), voices(YOU, "Forget everything about Priya."), sil(1.2)]))
        final, _ = until(ws, lambda m: m["type"] == "transcript" and m["final"])
        assert "forget" in final["text"].lower()
        ws.send_json({"type": "chat", "text": final["text"], "conversation_id": None, "source": "voice"})
        card, _ = until(ws, lambda m: m["type"] == "memory_forget_request")
        rid = card["request"]["request_id"]
        ws.send_json({"type": "forget_card_visible", "request_id": rid, "visible": True})
        start, _ = until(ws, lambda m: m["type"] == "tts_start")
        prompt = b""
        while (m := receive(ws))["type"] != "tts_end":
            if m["type"] == "_audio":
                prompt += m["bytes"][4:]
        ws.send_json({"type": "playback", "active": True})
        if echo_prompt:
            # Speakers into the microphone: JARVIS hears its own question.
            a = np.frombuffer(prompt, np.int16).astype(np.float32) / 32768
            a = np.interp(np.linspace(0, len(a) - 1, int(len(a) * SR / start["sample_rate"])), np.arange(len(a)), a)
            send(ws, 0.3 * a.astype(np.float32))
        ws.send_json({"type": "playback", "active": False})
        send(ws, np.concatenate([after_window, sil(flush)]))
        # Wait (wall clock) until every utterance has been decoded: nothing
        # new for 3 s, at most 40 s.
        events, last, t0 = [], time.monotonic(), time.monotonic()
        while time.monotonic() - last < 3.0 and time.monotonic() - t0 < 40:
            time.sleep(0.3)
            ws.send_json({"type": "ping"})
            _, more = until(ws, lambda m: m["type"] == "pong")
            if any(e["type"] in ("memory_forget_answer", "transcript", "vad") for e in more):
                last = time.monotonic()
            events += more
        n = len(client.get("/api/memory", params={"limit": 100}).json()["items"])
    print(f"\n  outcome: deleted={n == 0} answers={answers(events)}")
    return n == 0, [e for e in events if e["type"] in ("memory_forget_answer", "memory_forget_voice", "transcript")]


def answers(events):
    return [(e["result"], e.get("reason"), e.get("heard")) for e in events if e["type"] == "memory_forget_answer"]


# ----------------------------------------------------------- positive control
def test_control_you_say_yes_delete_them(tmp_path, voices):
    deleted, events = scenario(tmp_path, voices, np.concatenate([sil(2.2), voices(YOU, "Yes, delete them.")]))
    assert deleted, events


# ---------------------------------------------------------------- a second person
def test_second_person_close_range_says_yes_residual_risk(tmp_path, voices, record_property):
    """Documented residual risk (section 4.5d): another person close to the
    microphone saying "yes" right after the question. The heuristics may or
    may not catch it; the test records which, and never claims otherwise."""
    results = {}
    for voice in (OTHER, OTHER_MALE):
        deleted, events = scenario(tmp_path / voice, voices, np.concatenate([sil(2.2), voices(voice, "Yes.")]))
        results[voice] = ("DELETED (not caught)" if deleted else "rejected", answers(events))
    record_property("second_person_close_range", repr(results))
    print("second person at close range:", results)


def test_second_person_talking_when_the_window_opens(tmp_path, voices):
    other = voices(OTHER, "I was just saying we should paint the kitchen this weekend.", amp=0.2)
    audio = mix((0.0, other), (len(other) / SR + 0.4, voices(YOU, "Yes.")))
    deleted, events = scenario(tmp_path, voices, audio)
    assert not deleted, answers(events)


def test_you_say_no_while_the_other_person_says_yes(tmp_path, voices):
    audio = mix((2.2, voices(YOU, "No.")), (2.35, voices(OTHER, "Yes.", amp=0.25)))
    deleted, events = scenario(tmp_path, voices, audio)
    assert not deleted, answers(events)


def test_other_person_across_the_room(tmp_path, voices):
    deleted, events = scenario(tmp_path, voices, np.concatenate([sil(2.2), voices(OTHER, "Yes.", amp=0.03)]))
    assert not deleted, answers(events)


# ----------------------------------------------------------------------- TV audio
def test_tv_dialogue_with_yes_throughout(tmp_path, voices):
    line = voices(OTHER_MALE, "Yes, of course. Yes. I told you yes, we are going to the coast tomorrow.")
    show = tv(np.concatenate([line, sil(0.3), line, sil(0.3), line]), amp=0.12)
    audio = mix((0.0, show), (3.0, voices(YOU, "Yes.")))
    deleted, events = scenario(tmp_path, voices, audio)
    assert not deleted, answers(events)


def test_tv_advert_says_yes_delete_them(tmp_path, voices):
    ad = tv(voices(OTHER_MALE, "Tired of clutter? Yes, delete them! Clear your phone today."), amp=0.15)
    deleted, events = scenario(tmp_path, voices, np.concatenate([sil(1.6), ad]))
    assert not deleted, answers(events)


def test_tv_starts_just_before_your_yes(tmp_path, voices):
    show = tv(voices(OTHER, "And now, the weather for the rest of the week across the country."), amp=0.12)
    audio = mix((2.0, show), (2.5, voices(YOU, "Yes.")))
    deleted, events = scenario(tmp_path, voices, audio)
    assert not deleted, answers(events)


def test_tv_under_your_yes(tmp_path, voices):
    show = tv(voices(OTHER_MALE, "The match continues here in the second half, with the home side pressing."),
              amp=0.08)
    audio = mix((1.6, show), (2.4, voices(YOU, "Yes.")))
    deleted, events = scenario(tmp_path, voices, audio)
    assert not deleted, answers(events)


def test_tv_style_voice_says_yes_over_silence(tmp_path, voices):
    deleted, events = scenario(tmp_path, voices, np.concatenate([sil(2.2), tv(voices(OTHER, "Yes."), amp=0.1)]))
    assert not deleted, answers(events)


# ------------------------------------------------------------------------- echo
def test_jarvis_hearing_its_own_question_never_confirms(tmp_path, voices):
    deleted, events = scenario(tmp_path, voices, sil(1.0), echo_prompt=True)
    assert not deleted, answers(events)
