import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jarvis.main import create_app
from jarvis.voice.engines import VoiceEngines
from tests.fakes import FakeClient
from tests.voice_fakes import FakeSTT, FakeTTS, FakeVAD, frames, pcm, seed_prefs


def make_client(settings, fake_llm, stt=None, tts=None):
    # These are the Phase 2 (mic button / continuous listening) tests; the
    # wake-word mode has its own suite.
    seed_prefs(settings, activation="manual")
    engines = VoiceEngines(settings, stt=stt or FakeSTT(), tts=tts or FakeTTS(), vad_factory=FakeVAD)
    return TestClient(create_app(settings, llm_client=fake_llm, voice_engines=engines)), engines


@pytest.fixture
def voice_client(settings, fake_client):
    client, engines = make_client(settings, fake_client)
    with client:
        yield client, engines


def recv_until(ws, pred, limit=200):
    seen = []
    for _ in range(limit):
        m = ws.receive()
        if m.get("bytes") is not None:
            msg = {"type": "_audio", "bytes": m["bytes"]}
        else:
            import json
            msg = json.loads(m["text"])
        seen.append(msg)
        if pred(msg):
            return msg, seen
    raise AssertionError(f"condition never met: {[x['type'] for x in seen]}")


def is_type(t):
    return lambda m: m["type"] == t


def start_voice(ws):
    ws.receive_json()  # hello
    ws.send_json({"type": "voice_start", "sample_rate": 16000})
    return recv_until(ws, lambda m: m["type"] == "voice_state" and m["listening"])


def speak(ws, seconds=0.6, silence=1.0):
    for f in frames(pcm(seconds, True) + pcm(silence, False)):
        ws.send_bytes(f)


def test_utterance_is_detected_and_transcribed(voice_client):
    client, engines = voice_client
    with client.websocket_connect("/ws") as ws:
        _, seen = start_voice(ws)
        assert any(m["type"] == "voice_state" and m.get("loading") for m in seen)
        speak(ws)
        final, seen = recv_until(ws, lambda m: m["type"] == "transcript" and m["final"])
        assert final["text"] == "what time is it"
        events = [m.get("event") for m in seen if m["type"] == "vad"]
        assert events == ["speech_start", "speech_end"]
        assert engines.stt.calls[-1][1] is True  # final pass
    actions = [a["action"] for a in client.get("/api/activity").json()]
    assert "microphone on" in actions and "microphone off" in actions


def test_audio_is_ignored_until_mic_enabled_and_after_disable(voice_client):
    client, engines = voice_client
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        speak(ws)                          # mic never enabled: no processing
        ws.send_json({"type": "ping"})
        msg, seen = recv_until(ws, is_type("pong"))
        assert not any(m["type"] in ("vad", "transcript") for m in seen)
        ws.send_json({"type": "voice_start", "sample_rate": 16000})
        recv_until(ws, lambda m: m["type"] == "voice_state" and m["listening"])
        ws.send_json({"type": "voice_stop"})
        recv_until(ws, lambda m: m["type"] == "voice_state" and not m["listening"])
        speak(ws)
        ws.send_json({"type": "ping"})
        _, seen = recv_until(ws, is_type("pong"))
        assert not any(m["type"] in ("vad", "transcript") for m in seen)
    assert engines.stt.calls == []


def test_switching_the_mic_off_drops_speech_still_being_transcribed(settings, fake_client):
    import threading

    release = threading.Event()

    class SlowSTT(FakeSTT):
        def transcribe(self, audio, final=True):
            release.wait(5)
            return super().transcribe(audio, final)

    client, _ = make_client(settings, fake_client, stt=SlowSTT(text="delete everything"))
    with client, client.websocket_connect("/ws") as ws:
        start_voice(ws)
        speak(ws)
        recv_until(ws, lambda m: m["type"] == "vad" and m["event"] == "speech_end")
        ws.send_json({"type": "voice_stop"})          # off while it is still being transcribed
        recv_until(ws, lambda m: m["type"] == "voice_state" and not m["listening"])
        release.set()
        ws.send_json({"type": "ping"})
        _, seen = recv_until(ws, is_type("pong"))
        import time
        time.sleep(0.2)
        ws.send_json({"type": "ping"})
        _, more = recv_until(ws, is_type("pong"))
        assert not any(m["type"] == "transcript" and m.get("text") for m in seen + more)


def test_malformed_audio_frames_are_ignored(voice_client):
    client, _ = voice_client
    with client.websocket_connect("/ws") as ws:
        start_voice(ws)
        ws.send_bytes(b"\x01\x02\x03")              # odd length
        ws.send_bytes(b"\x00" * (70 * 1024))         # oversized
        ws.send_json({"type": "ping"})
        recv_until(ws, is_type("pong"))
        speak(ws)                                    # still works afterwards
        recv_until(ws, lambda m: m["type"] == "transcript" and m["final"])


def test_wrong_sample_rate_rejected(voice_client):
    client, _ = voice_client
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "voice_start", "sample_rate": 44100})
        err, _ = recv_until(ws, is_type("voice_error"))
        assert err["component"] == "mic" and "16000" in err["message"]


def test_missing_stt_model_reports_error(settings, fake_client):
    client, _ = make_client(settings, fake_client, stt=FakeSTT(available=False))
    with client, client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "voice_start", "sample_rate": 16000})
        err, _ = recv_until(ws, is_type("voice_error"))
        assert err["component"] == "stt" and "download_models.py" in err["message"]
        state, _ = recv_until(ws, is_type("voice_state"))
        assert state["listening"] is False
        status = client.get("/api/voice/status").json()
        assert status["stt"]["installed"] is False and "not installed" in status["stt"]["error"]


def test_voice_turn_is_spoken(voice_client, fake_client):
    client, engines = voice_client
    fake_client.script("It is ", "half past nine. ", "Anything else?")
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "what time is it", "source": "voice"})
        start, _ = recv_until(ws, is_type("tts_start"))
        assert start["sample_rate"] == 22050 and start["voice"] == "en_GB-alan-medium"
        audio, _ = recv_until(ws, is_type("_audio"))
        assert struct.unpack("<I", audio["bytes"][:4])[0] == start["speech_id"]
        recv_until(ws, is_type("tts_end"))
    spoken = [s for s, _, _ in engines.tts.spoken]
    assert spoken == ["It is half past nine.", "Anything else?"]


def test_typed_turn_is_silent_unless_enabled(voice_client, fake_client):
    client, engines = voice_client
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "hello"})
        recv_until(ws, lambda m: m["type"] == "status" and m["state"] == "idle")
    assert engines.tts.spoken == []
    client.put("/api/voice/settings", json={"speak_typed": True, "speed": 1.4})
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "hello"})
        recv_until(ws, is_type("tts_end"))
    assert engines.tts.spoken and engines.tts.spoken[0][2] == 1.4


def test_barge_in_stops_reply_and_speech(voice_client, fake_client):
    client, engines = voice_client
    fake_client.script(*[f"Sentence number {i}. " for i in range(100)], delay=0.03)
    with client.websocket_connect("/ws") as ws:
        start_voice(ws)
        ws.send_json({"type": "chat", "text": "tell me a story", "source": "voice"})
        recv_until(ws, is_type("_audio"))
        ws.send_json({"type": "playback", "active": True})
        # The user talks over JARVIS.
        for f in frames(pcm(0.5, True)):
            ws.send_bytes(f)
        _, seen = recv_until(ws, is_type("cancelled"))
        types = [m["type"] for m in seen]
        assert "tts_stop" in types
        assert types.index("vad") < types.index("tts_stop")
        # ...and their new request is handled.
        for f in frames(pcm(1.0, False)):
            ws.send_bytes(f)
        final, _ = recv_until(ws, lambda m: m["type"] == "transcript" and m["final"])
        assert final["text"] == "what time is it"
    assert fake_client.streams[0].closed
    actions = [a["action"] for a in client.get("/api/activity").json()]
    assert "barge-in" in actions and "interrupted" in actions


def test_speech_while_idle_is_not_a_barge_in(voice_client):
    client, _ = voice_client
    with client.websocket_connect("/ws") as ws:
        start_voice(ws)
        speak(ws)
        _, seen = recv_until(ws, lambda m: m["type"] == "transcript" and m["final"])
        assert not any(m["type"] in ("tts_stop", "cancelled") for m in seen)


def test_cancel_stops_speech_after_text_finished(voice_client, fake_client):
    client, _ = voice_client
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "tts_preview"})
        recv_until(ws, is_type("tts_start"))
        ws.send_json({"type": "cancel"})
        recv_until(ws, is_type("tts_stop"))


def test_tts_failure_reported(settings, fake_client):
    client, _ = make_client(settings, fake_client, tts=FakeTTS(fail=True))
    with client, client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "hi", "source": "voice"})
        err, _ = recv_until(ws, is_type("voice_error"))
        assert err["component"] == "tts"


def test_reconnect_resumes_listening(voice_client):
    client, _ = voice_client
    with client.websocket_connect("/ws") as ws:
        start_voice(ws)
    # connection dropped while listening; a new one can listen again
    with client.websocket_connect("/ws") as ws:
        start_voice(ws)
        speak(ws)
        recv_until(ws, lambda m: m["type"] == "transcript" and m["final"])
    # The dropped connection is cleaned up asynchronously on the server.
    import time
    deadline = time.monotonic() + 3
    while True:
        log = client.get("/api/activity").json()
        if any(a["action"] == "microphone off" and a["detail"] == "connection closed" for a in log):
            break
        assert time.monotonic() < deadline, "disconnect was not logged"
        time.sleep(0.05)


def test_settings_api_roundtrip_validation_and_broadcast(voice_client):
    client, _ = voice_client
    assert client.get("/api/voice/settings").json()["retain_audio"] is False
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        r = client.put("/api/voice/settings", json={"voice": "en_US-ryan-high", "volume": 0.5})
        assert r.status_code == 200 and r.json()["voice"] == "en_US-ryan-high"
        msg, _ = recv_until(ws, is_type("voice_settings"))
        assert msg["settings"]["volume"] == 0.5
    assert client.put("/api/voice/settings", json={"voice": "nope"}).status_code == 422
    assert client.put("/api/voice/settings", json={"speed": 5}).status_code == 422
    assert client.put("/api/voice/settings", json={"end_silence_ms": 10}).status_code == 422
    voices = client.get("/api/voice/voices").json()
    assert [v["id"] for v in voices] == ["en_GB-alan-medium", "en_US-ryan-high"]


def test_settings_survive_restart(settings, fake_client):
    client, _ = make_client(settings, fake_client)
    with client:
        client.put("/api/voice/settings", json={"speed": 1.2, "mic_device_id": "abc"})
    client2, engines2 = make_client(settings, fake_client)
    with client2:
        got = client2.get("/api/voice/settings").json()
        assert got["speed"] == 1.2 and got["mic_device_id"] == "abc"


def test_audio_not_retained_unless_opted_in(voice_client, settings):
    client, _ = voice_client
    rec: Path = settings.recordings_dir
    with client.websocket_connect("/ws") as ws:
        start_voice(ws)
        speak(ws)
        recv_until(ws, lambda m: m["type"] == "transcript" and m["final"])
    assert not rec.exists() or not any(rec.iterdir())

    client.put("/api/voice/settings", json={"retain_audio": True})
    with client.websocket_connect("/ws") as ws:
        start_voice(ws)
        speak(ws)
        recv_until(ws, lambda m: m["type"] == "transcript" and m["final"])
    files = list(rec.glob("*.wav"))
    assert len(files) == 1 and files[0].stat().st_size > 10_000
    log = client.get("/api/activity").json()
    assert any("audio retention ENABLED" in a["detail"] for a in log)


def test_voice_turn_marks_message_and_requests_spoken_style(voice_client, fake_client):
    client, _ = voice_client
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "what time is it", "source": "voice"})
        _, seen = recv_until(ws, is_type("done"))
        user = next(m for m in seen if m["type"] == "user_message")["message"]
        assert user["meta"] == {"source": "voice"}
    assert "spoken" in fake_client.calls[0]["messages"][-1]["content"]
