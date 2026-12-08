"""Wake-word mode over the WebSocket, with fast fake engines.

FakeWakeEngine scores a constant-level tone (``wake_pcm``) at a chosen
confidence and everything else at 0, so thresholds can be tested exactly.
"""

import contextlib

import pytest
from fastapi.testclient import TestClient

from jarvis.main import create_app
from jarvis.voice.engines import VoiceEngines
from tests.fakes import FakeClient
from tests.test_voice_ws import is_type, recv_until
from tests.voice_fakes import FakeSTT, FakeTTS, FakeVAD, FakeWakeEngine, frames, pcm, seed_prefs, wake_pcm


def make_client(settings, fake_llm, wake=None, stt=None, **prefs):
    seed_prefs(settings, **{"activation": "wake_word", **prefs})
    # The fake recogniser "hears" the phrase, so wakes are confirmed.
    engines = VoiceEngines(settings, stt=stt or FakeSTT(text="Hey Jarvis, what time is it?"),
                           tts=FakeTTS(), vad_factory=FakeVAD,
                           wake=wake or FakeWakeEngine())
    return TestClient(create_app(settings, llm_client=fake_llm, voice_engines=engines)), engines


@pytest.fixture
def wake_client(settings, fake_client):
    """make_client(...) whose app stays up until the test ends."""
    with contextlib.ExitStack() as stack:
        def factory(**kw):
            client, engines = make_client(settings, fake_client, **kw)
            stack.enter_context(client)
            return client, engines
        yield factory


def send_audio(ws, data: bytes):
    for f in frames(data):
        ws.send_bytes(f)


def sync(ws):
    """Wait until the server has processed everything sent so far."""
    ws.send_json({"type": "ping"})
    _, seen = recv_until(ws, is_type("pong"), limit=400)
    return seen


def start(ws):
    ws.receive_json()  # hello
    ws.send_json({"type": "voice_start", "sample_rate": 16000})
    return recv_until(ws, lambda m: m["type"] == "voice_state" and m["listening"])


def is_phase(phase):
    return lambda m: m["type"] == "voice_state" and m.get("phase") == phase


def wake_and_ask(ws):
    """Say the wake word, then a request; returns the final transcript."""
    send_audio(ws, wake_pcm(0.4) + pcm(0.6, True) + pcm(1.0, False))
    final, seen = recv_until(ws, lambda m: m["type"] == "transcript" and m["final"], limit=400)
    return final, seen


def finish_reply(ws, final):
    ws.send_json({"type": "chat", "text": final["text"], "source": "voice"})
    recv_until(ws, is_type("tts_end"), limit=400)


def test_armed_mode_only_listens_for_the_wake_word(wake_client, fake_client):
    client, engines = wake_client()
    with client.websocket_connect("/ws") as ws:
        state, _ = start(ws)
        assert (state["mode"], state["phase"]) == ("wake", "armed")
        send_audio(ws, pcm(2.0, True) + pcm(1.0, False))     # talking, no wake word
        seen = sync(ws)
        assert not any(m["type"] in ("vad", "transcript", "wake") for m in seen)
        assert engines.wake.samples_seen >= 16000 * 3       # audio was scored...
        assert engines.stt.calls == []                      # ...but never transcribed
    entries = client.get("/api/activity").json()
    mic_on = next(e for e in entries if e["action"] == "microphone on")
    assert "Hey JARVIS" in mic_on["detail"]


def test_wake_word_opens_a_request_and_is_stripped(wake_client, fake_client):
    stt = FakeSTT(text="Hey Jarvis, what time is it?")
    client, engines = wake_client(stt=stt)
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, seen = wake_and_ask(ws)
        wake = next(m for m in seen if m["type"] == "wake")
        assert wake["score"] == pytest.approx(1.0) and wake["source"] == "voice"
        assert any(is_phase("awake")(m) for m in seen)
        assert [m["event"] for m in seen if m["type"] == "vad"] == ["speech_start", "speech_end"]
        assert final["text"] == "What time is it?"
        assert engines.wake.detectors[0].resets >= 1        # fresh detector after a hit
    actions = [a["action"] for a in client.get("/api/activity").json()]
    assert "wake word" in actions


def test_only_the_wake_phrase_keeps_listening_for_the_request(wake_client, fake_client):
    stt = FakeSTT(text="Hey, Jarvis.")
    client, _ = wake_client(stt=stt)
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, _ = wake_and_ask(ws)
        assert final["text"] == ""                          # nothing sent to Claude
        stt.text = "Set a timer for ten minutes."
        send_audio(ws, pcm(0.6, True) + pcm(1.0, False))
        final, seen = recv_until(ws, lambda m: m["type"] == "transcript" and m["final"], limit=400)
        assert final["text"] == "Set a timer for ten minutes."
        assert not any(is_phase("armed")(m) for m in seen)


def test_rearms_when_no_request_follows(wake_client, fake_client):
    client, engines = wake_client()
    with client.websocket_connect("/ws") as ws:
        start(ws)
        send_audio(ws, wake_pcm(0.4) + pcm(5.0, False))
        seen = sync(ws)
        assert any(is_phase("awake")(m) for m in seen) and not any(is_phase("armed")(m) for m in seen)
        send_audio(ws, pcm(4.0, False))                     # 8 s window has passed
        state, _ = recv_until(ws, is_phase("armed"), limit=400)
        assert state["reason"] == "timeout"
    assert len(engines.stt.calls) == 1                     # only the wake confirmation


def test_follow_up_window_then_rearm(wake_client, fake_client):
    fake_client.script("It is noon.")
    client, _ = wake_client(followup_s=2.0)
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, _ = wake_and_ask(ws)
        finish_reply(ws, final)
        ws.send_json({"type": "playback", "active": True})    # the UI is playing the reply
        send_audio(ws, pcm(0.3, False))
        ws.send_json({"type": "playback", "active": False})
        send_audio(ws, pcm(1.0, False))
        seen = sync(ws)
        assert not any(is_phase("armed")(m) for m in seen)  # follow-up without the wake word
        send_audio(ws, pcm(1.5, False))
        recv_until(ws, is_phase("armed"), limit=400)


def test_follow_up_disabled_rearms_after_reply(wake_client, fake_client):
    fake_client.script("It is noon.")
    client, _ = wake_client(followup_s=0)
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, _ = wake_and_ask(ws)
        finish_reply(ws, final)
        ws.send_json({"type": "playback", "active": True})
        send_audio(ws, pcm(0.2, False))
        ws.send_json({"type": "playback", "active": False})
        send_audio(ws, pcm(0.2, False))
        recv_until(ws, is_phase("armed"), limit=400)


def test_wake_word_interrupts_jarvis(wake_client, fake_client):
    fake_client.script("It is noon. Shall I go on?")
    client, _ = wake_client()
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, _ = wake_and_ask(ws)
        finish_reply(ws, final)
        ws.send_json({"type": "playback", "active": True})
        send_audio(ws, wake_pcm(0.4))
        _, seen = recv_until(ws, is_type("wake"), limit=400)
        recv_until(ws, is_type("tts_stop"), limit=400)
    barge = [a for a in client.get("/api/activity").json() if a["action"] == "barge-in"]
    assert barge and "Hey JARVIS" in barge[0]["detail"]


def test_jarvis_saying_its_own_name_does_not_wake_it(wake_client, fake_client):
    fake_client.script("At your service. I am JARVIS.")
    client, _ = wake_client(followup_s=0)
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, _ = wake_and_ask(ws)
        finish_reply(ws, final)
        ws.send_json({"type": "playback", "active": True})
        send_audio(ws, wake_pcm(0.5))                        # echo of "...JARVIS"
        ws.send_json({"type": "playback", "active": False})
        send_audio(ws, wake_pcm(0.5))                        # still echoing (guard tail)
        send_audio(ws, pcm(1.5, False))                      # echo gone
        seen = sync(ws)
        assert not any(m["type"] == "wake" for m in seen)
        assert any(is_phase("armed")(m) for m in seen)        # back to waiting for the phrase
        send_audio(ws, wake_pcm(0.4))                        # the user, for real
        recv_until(ws, is_type("wake"), limit=400)


def test_playback_raises_the_threshold(wake_client, fake_client):
    fake_client.script("It is noon.")
    client, _ = wake_client(wake_sensitivity=0.5)   # threshold 0.5
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, _ = wake_and_ask(ws)
        finish_reply(ws, final)
        ws.send_json({"type": "playback", "active": True})
        send_audio(ws, wake_pcm(0.5, score=0.6))             # would wake when quiet
        assert not any(m["type"] == "wake" for m in sync(ws))
        send_audio(ws, wake_pcm(0.5, score=0.9))             # clearly said over playback
        recv_until(ws, is_type("wake"), limit=400)


def test_sensitivity_controls_the_threshold(wake_client, fake_client):
    client, _ = wake_client(wake_sensitivity=0.3)   # threshold 0.7
    with client.websocket_connect("/ws") as ws:
        start(ws)
        send_audio(ws, wake_pcm(0.5, score=0.6) + pcm(0.3, False))
        assert not any(m["type"] == "wake" for m in sync(ws))
        r = client.put("/api/voice/settings", json={"wake_sensitivity": 0.5})
        assert r.status_code == 200
        send_audio(ws, wake_pcm(0.5, score=0.6))             # applies immediately
        recv_until(ws, is_type("wake"), limit=400)


def test_speech_does_not_interrupt_when_disabled(wake_client, fake_client):
    fake_client.script("It is noon.")
    client, _ = wake_client(interrupt_on_speech=False)
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, _ = wake_and_ask(ws)
        finish_reply(ws, final)
        ws.send_json({"type": "playback", "active": True})
        send_audio(ws, pcm(1.0, True) + pcm(0.3, False))     # the user talks over JARVIS
        seen = sync(ws)
        assert not any(m["type"] in ("vad", "tts_stop", "transcript") for m in seen)
        send_audio(ws, wake_pcm(0.4))                        # the wake word still works
        recv_until(ws, is_type("tts_stop"), limit=400)


def test_talk_now_without_the_phrase(wake_client, fake_client):
    client, _ = wake_client()
    with client.websocket_connect("/ws") as ws:
        start(ws)
        ws.send_json({"type": "wake_now"})
        wake, _ = recv_until(ws, is_type("wake"))
        assert wake["source"] == "manual"
        send_audio(ws, pcm(0.6, True) + pcm(1.0, False))
        final, _ = recv_until(ws, lambda m: m["type"] == "transcript" and m["final"], limit=400)
        assert final["text"] == "What time is it?"
    details = [a["detail"] for a in client.get("/api/activity").json() if a["action"] == "wake word"]
    assert details == ["listening on request"]


def test_missing_wake_model_is_reported_not_bypassed(wake_client, fake_client):
    client, engines = wake_client(wake=FakeWakeEngine(installed=False))
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "voice_start", "sample_rate": 16000})
        err, seen = recv_until(ws, is_type("voice_error"))
        assert err["component"] == "wake"
        assert "download_models.py" in err["message"] and "Mic button" in err["message"]
        state, _ = recv_until(ws, lambda m: m["type"] == "voice_state" and not m["loading"])
        assert state["listening"] is False                   # never falls back to open listening
        send_audio(ws, pcm(0.6, True) + pcm(1.0, False))
        assert not any(m["type"] == "transcript" for m in sync(ws))
    assert engines.stt.calls == []


def test_manual_activation_does_not_run_the_detector(wake_client, fake_client):
    client, engines = wake_client(activation="manual")
    with client.websocket_connect("/ws") as ws:
        state, _ = start(ws)
        assert (state["mode"], state["phase"]) == ("manual", "listening")
        send_audio(ws, pcm(0.6, True) + pcm(1.0, False))
        recv_until(ws, lambda m: m["type"] == "transcript" and m["final"], limit=400)
    assert engines.wake.detectors == [] and engines.wake.samples_seen == 0


def test_wake_settings_are_validated_logged_and_reported(wake_client, fake_client):
    client, _ = wake_client()
    status = client.get("/api/voice/status").json()["wake"]
    assert status["installed"] and status["active_label"] == "Hey JARVIS"
    assert {m["id"] for m in status["models"]} == {"hey_jarvis_v0.1", "alexa_v0.1"}
    assert client.put("/api/voice/settings", json={"wake_model": "nope"}).status_code == 422
    assert client.put("/api/voice/settings", json={"wake_sensitivity": 1.5}).status_code == 422
    assert client.put("/api/voice/settings", json={"activation": "always"}).status_code == 422
    r = client.put("/api/voice/settings", json={"activation": "manual", "wake_model": "alexa_v0.1"})
    assert r.status_code == 200 and r.json()["activation"] == "manual"
    entry = next(a for a in client.get("/api/activity").json() if a["action"] == "voice settings updated")
    assert "wake word off" in entry["detail"]


def test_unconfirmed_wake_is_dropped_before_reaching_claude(wake_client, fake_client):
    # The detector fires, but Whisper hears a different name: a near-miss.
    client, engines = wake_client(stt=FakeSTT(text="Hey Travis, what time is it?"))
    with client.websocket_connect("/ws") as ws:
        start(ws)
        send_audio(ws, wake_pcm(0.4) + pcm(0.6, True) + pcm(1.0, False))
        recv_until(ws, is_type("wake_rejected"), limit=400)
        state, seen = recv_until(ws, is_phase("armed"), limit=400)
        assert state["reason"] == "not_confirmed"
        send_audio(ws, pcm(0.3, False))
        seen += sync(ws)
        texts = [m["text"] for m in seen if m["type"] == "transcript" and m["final"]]
        assert all(t == "" for t in texts)                    # nothing becomes a request
        assert not any(m["type"] == "transcript" and not m["final"] and m["text"] for m in seen)
    assert fake_client.calls == []
    entries = [a for a in client.get("/api/activity").json() if a["action"] == "wake word"]
    assert entries and "not confirmed" in entries[0]["detail"]
    assert "Travis" not in entries[0]["detail"]               # unaddressed speech is not logged


# ---- validation tooling: the diagnostics panel's data ----------------------

def test_monitor_reports_scores_and_counts_only_while_open(wake_client, fake_client):
    client, _ = wake_client(stt=FakeSTT(text="Hey Travis, what time is it?"))
    with client.websocket_connect("/ws") as ws:
        start(ws)
        send_audio(ws, pcm(1.0, False))
        assert not any(m["type"] in ("wake_level", "wake_check") for m in sync(ws))   # panel closed
        ws.send_json({"type": "wake_monitor", "on": True})
        send_audio(ws, pcm(1.0, False) + wake_pcm(0.4, score=0.3) + pcm(0.6, False))
        levels = [m for m in sync(ws) if m["type"] == "wake_level"]
        assert levels and max(m["score"] for m in levels) == pytest.approx(0.3, abs=0.01)
        assert levels[-1]["threshold"] == pytest.approx(0.5) and levels[-1]["phase"] == "armed"
        assert levels[-1]["stats"]["max_idle"] == pytest.approx(0.3, abs=0.01)
        assert levels[-1]["stats"]["listened_s"] >= 2.0
        send_audio(ws, wake_pcm(0.4) + pcm(0.6, True) + pcm(1.0, False))       # a near-miss
        check, _ = recv_until(ws, is_type("wake_check"), limit=400)
        assert check == {"type": "wake_check", "confirmed": False, "heard": "Hey Travis, what time is it?"}
        recv_until(ws, is_phase("armed"), limit=400)
        send_audio(ws, pcm(0.5, False))
        stats = [m for m in sync(ws) if m["type"] == "wake_level"][-1]["stats"]
        assert (stats["detections"], stats["confirmed"], stats["rejected"]) == (1, 0, 1)
        ws.send_json({"type": "wake_monitor", "on": False})
        send_audio(ws, pcm(1.0, False))
        assert not any(m["type"] == "wake_level" for m in sync(ws))
    # The heard text went to the open panel only, never to the activity log.
    assert not any("Travis" in (a["detail"] or "") for a in client.get("/api/activity").json())


def test_monitor_counts_playback_and_self_mentions(wake_client, fake_client):
    fake_client.script("I am JARVIS, at your service.")
    client, _ = wake_client()
    with client.websocket_connect("/ws") as ws:
        start(ws)
        ws.send_json({"type": "wake_monitor", "on": True})
        final, _ = wake_and_ask(ws)
        finish_reply(ws, final)
        ws.send_json({"type": "playback", "active": True})
        send_audio(ws, pcm(0.3, False))
        # Re-armed while JARVIS (still) talks, then it says its own name.
        ws.send_json({"type": "chat", "text": "who are you", "source": "voice"})
        recv_until(ws, is_type("tts_end"), limit=400)
        send_audio(ws, wake_pcm(0.4, score=0.95) + pcm(0.4, False))
        stats = [m for m in sync(ws) if m["type"] == "wake_level"][-1]["stats"]
        assert stats["suppressed_self"] >= 1 and stats["during_playback"] == 0
        assert stats["confirmed"] == 1


def test_latency_is_reported_for_a_spoken_turn(wake_client, fake_client):
    fake_client.script("It is noon.")
    client, _ = wake_client()
    with client.websocket_connect("/ws") as ws:
        start(ws)
        final, _ = wake_and_ask(ws)
        assert final["stt_ms"] >= 0 and final["audio_ms"] > 0
        ws.send_json({"type": "chat", "text": final["text"], "source": "voice"})
        lat, _ = recv_until(ws, is_type("latency"), limit=400)
        assert 0 <= lat["first_token_ms"] <= lat["first_audio_ms"] <= lat["total_ms"]


def test_latency_for_a_silent_typed_turn_has_no_audio_figures(wake_client, fake_client):
    fake_client.script("Hello.")
    client, _ = wake_client()
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "hi", "source": "text"})
        lat, _ = recv_until(ws, is_type("latency"), limit=400)
        assert "first_audio_ms" not in lat and "total_ms" not in lat
