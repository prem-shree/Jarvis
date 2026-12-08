"""End to end through the WebSocket with the REAL models (Silero, Whisper, Piper).

Skipped when models aren't downloaded. Only the LLM is faked.
"""

import json
import struct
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
         and (MODELS / "piper" / "en_GB-alan-medium.onnx").exists()),
    reason="speech models not downloaded",
)


def receive(ws):
    m = ws.receive()
    return {"type": "_audio", "bytes": m["bytes"]} if m.get("bytes") is not None else json.loads(m["text"])


def test_spoken_question_gets_spoken_answer(tmp_path, real_speech):
    settings = Settings(_env_file=None, anthropic_api_key="k", db_path=tmp_path / "j.db",
                        frontend_dist=tmp_path / "none", models_dir=MODELS,
                        recordings_dir=tmp_path / "rec")
    seed_prefs(settings, activation="manual")
    llm = FakeClient().script("Certainly. ", "I'll remind you tomorrow.")
    client = TestClient(create_app(settings, llm_client=llm))
    mic = np.concatenate([np.zeros(8000, np.float32), real_speech, np.zeros(20000, np.float32)])
    mic_pcm = (mic * 32767).astype("<i2").tobytes()

    with client, client.websocket_connect("/ws") as ws:
        receive(ws)
        ws.send_json({"type": "voice_start", "sample_rate": 16000})
        while not ((m := receive(ws))["type"] == "voice_state" and m["listening"]):
            assert m["type"] != "voice_error", m
        for i in range(0, len(mic_pcm), 1024):   # 32 ms frames, like the browser
            ws.send_bytes(mic_pcm[i:i + 1024])
        while not ((m := receive(ws))["type"] == "transcript" and m["final"]):
            pass
        assert "remind me to call my mother tomorrow" in m["text"].lower()

        # The UI forwards the final transcript as a voice chat turn.
        ws.send_json({"type": "chat", "text": m["text"], "source": "voice"})
        audio = b""
        start = None
        while True:
            m = receive(ws)
            if m["type"] == "tts_start":
                start = m
            elif m["type"] == "_audio":
                assert struct.unpack("<I", m["bytes"][:4])[0] == start["speech_id"]
                audio += m["bytes"][4:]
            elif m["type"] == "tts_end":
                break
        assert start["sample_rate"] == 22050
        seconds = len(audio) / 2 / 22050
        assert 1.5 < seconds < 8, seconds          # two short sentences of real speech
        pcm = np.frombuffer(audio, np.int16)
        assert np.abs(pcm).max() > 3000            # not silence

        convs = client.get("/api/conversations").json()
        assert convs and convs[0]["title"].lower().startswith("hey jarvis")


# ---- Phase 3: wake word, all real models -------------------------------

needs_wake = pytest.mark.skipif(not (MODELS / "wakeword" / "hey_jarvis_v0.1.onnx").exists(),
                                reason="wake-word models not downloaded")


def say16k(text, voice="en_GB-alan-medium"):
    from jarvis.voice.tts import TextToSpeech

    tts = TextToSpeech(MODELS, voice)
    a = np.frombuffer(b"".join(tts.synthesize(text, voice)), np.int16).astype(np.float32) / 32768
    n = int(len(a) * 16000 / tts.sample_rate(voice))
    return np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)


def run_mic(ws, audio):
    """Stream audio like the browser; return every message until all utterances are final."""
    data = (np.concatenate([np.zeros(16000, np.float32), audio, np.zeros(40000, np.float32)])
            * 0.8 * 32767).astype("<i2").tobytes()
    for i in range(0, len(data), 1024):
        ws.send_bytes(data[i:i + 1024])
    ws.send_json({"type": "ping"})
    seen = []
    while True:
        m = receive(ws)
        seen.append(m)
        if m["type"] == "pong":
            break
    ends = sum(1 for m in seen if m["type"] == "vad" and m["event"] == "speech_end")
    while sum(1 for m in seen if m["type"] == "transcript" and m["final"]) < ends:
        seen.append(receive(ws))
    return seen


def wake_app(tmp_path):
    settings = Settings(_env_file=None, anthropic_api_key="k", db_path=tmp_path / "j.db",
                        frontend_dist=tmp_path / "none", models_dir=MODELS, recordings_dir=tmp_path / "rec")
    seed_prefs(settings, activation="wake_word")
    llm = FakeClient().script("Of course.")
    return TestClient(create_app(settings, llm_client=llm)), llm


def start_mic(ws):
    receive(ws)
    ws.send_json({"type": "voice_start", "sample_rate": 16000})
    while not ((m := receive(ws))["type"] == "voice_state" and m["listening"]):
        assert m["type"] != "voice_error", m
    assert m["phase"] == "armed"


@needs_wake
def test_hey_jarvis_end_to_end(tmp_path, real_speech):
    client, llm = wake_app(tmp_path)
    with client:
        with client.websocket_connect("/ws") as ws:
            start_mic(ws)
            seen = run_mic(ws, real_speech)       # "Hey Jarvis, remind me to call my mother tomorrow."
            assert any(m["type"] == "wake" for m in seen)
            finals = [m["text"] for m in seen if m["type"] == "transcript" and m["final"] and m["text"]]
            assert len(finals) == 1
            assert finals[0].lower().startswith("remind me to call my mother tomorrow")
            assert "jarvis" not in finals[0].lower()
            ws.send_json({"type": "chat", "text": finals[0], "source": "voice"})
            while receive(ws)["type"] != "tts_end":
                pass
        assert llm.calls and llm.calls[0]["messages"][0]["content"].lower().startswith("remind me")
        details = [a["detail"] for a in client.get("/api/activity").json() if a["action"] == "wake word"]
        assert any("heard" in d for d in details)


@needs_wake
def test_near_miss_and_ordinary_speech_never_reach_claude(tmp_path):
    client, llm = wake_app(tmp_path)
    with client, client.websocket_connect("/ws") as ws:
        start_mic(ws)
        for text in ["Hey Travis, remind me to call my mother tomorrow.",
                     "Hey Travis, what's the weather like?",
                     "A jar of this, please. Thank you.",
                     "I told Travis the meeting moved to Thursday."]:
            seen = run_mic(ws, say16k(text))
            leaked = [m["text"] for m in seen if m["type"] == "transcript" and m["text"]]
            assert leaked == [], (text, leaked)
    assert llm.calls == []
