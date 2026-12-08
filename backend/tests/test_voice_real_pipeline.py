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
