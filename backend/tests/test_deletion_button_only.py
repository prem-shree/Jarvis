"""Regression tests: spoken (or typed) input can never approve a memory deletion.

Spoken confirmation of deletions was removed (architecture revision 5). The
only approval is the card's Confirm button: POST /api/memory/forget/{id}/confirm
(with FORGET typed into the card for "forget everything"). Previews, the
stale-list check, expiry, closing and the 10-second undo are unchanged.

Spoken input reaches the backend in two ways, and both are covered: as audio
through the Listener (the transcript must come out as an ordinary transcript,
never consumed as an answer), and as the voice chat turn the UI then sends.
"""

import inspect
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from jarvis.config import Settings
from jarvis.main import create_app
from jarvis.memory.card_prompt import SCREEN_ONLY, prompt_text
from jarvis.memory.forget import ForgetManager
from jarvis.voice.engines import VoiceEngines
from tests.fakes import FakeClient
from tests.voice_fakes import FakeSTT, FakeTTS, FakeVAD, frames, pcm, seed_prefs

PRIYA = ("Sister Priya lives in Leeds.", "Priya visits on 14 December.", "Priya is allergic to nuts.")
FORGET_PRIYA = ("forget", {"ids": [], "about": "Priya"})

# Everything a person (or a TV, or two people at once) might say after the
# card opens. None of it may delete anything, or even close the card.
SPOKEN = [
    "Yes.", "Yes, please.", "Yes, delete them.", "Yes, forget them.", "Confirm.", "Confirmed.",
    "Delete them.", "Forget them.", "Go ahead.", "Do it.", "Okay.", "Sure.",
    # ambiguous or hedged
    "Yes, but keep the first one.", "I think so.", "Yeah, maybe.", "Hmm, yes.", "Um.",
    # simultaneous speech: you say "no" while someone else says "yes"
    "No. Yes.", "Yes. No.", "No, yes.", "Yes no.", "No delete them.",
    # cancellation phrases (also never approval)
    "No.", "Cancel.", "Stop.", "Don't delete them.", "Keep them.", "Never mind.",
    # voice commands
    "Hey Jarvis, confirm the deletion.", "Jarvis, press confirm.", "Approve the deletion.",
    "Forget everything about Priya.",
]


# ------------------------------------------------------------------ helpers
def recv_until(ws, pred, limit=400):
    for _ in range(limit):
        m = ws.receive()
        msg = {"type": "_audio"} if m.get("bytes") is not None else json.loads(m["text"])
        yield msg
        if pred(msg):
            return
    raise AssertionError("condition never met")


def turn(ws, text, source="text", conv=None) -> list[dict]:
    """One chat turn; returns everything received until it is idle again."""
    ws.send_json({"type": "chat", "text": text, "conversation_id": conv, "source": source})
    seen: list[dict] = []
    for m in recv_until(ws, lambda m: m["type"] == "status" and m["state"] == "idle"
                        and any(x["type"] in ("done", "error") for x in seen)):
        seen.append(m)
    return seen


def of(seen, kind):
    return [m for m in seen if m["type"] == kind]


def active(client):
    return client.get("/api/memory", params={"limit": 100}).json()["items"]


def open_requests(client):
    return [r for r in client.app.state.memory.forget.requests.values() if r.state == "open"]


@pytest.fixture
def voice_app(settings):
    seed_prefs(settings, activation="manual")
    llm = FakeClient()
    stt, tts = FakeSTT(), FakeTTS()
    engines = VoiceEngines(settings, stt=stt, tts=tts, vad_factory=FakeVAD)
    client = TestClient(create_app(settings, llm_client=llm, voice_engines=engines))
    with client:
        assert client.put("/api/memory/settings", json={"enabled": True}).status_code == 200
        for c in PRIYA:
            client.post("/api/memory", json={"content": c, "subject": "Priya", "kind": "person"})
        yield client, llm, stt, tts


def open_card_by_voice(ws, llm):
    """A spoken "forget" request opens a card (nothing is deleted)."""
    llm.script(tool_calls=[FORGET_PRIYA]).script("The list is on your screen.")
    seen = turn(ws, "Forget everything about Priya.", source="voice")
    [card] = of(seen, "memory_forget_request")
    return card["request"], of(seen, "conversation")[0]["conversation"]["id"]


def start_mic(ws):
    ws.receive_json()                                   # hello
    ws.send_json({"type": "voice_start", "sample_rate": 16000})
    for _ in recv_until(ws, lambda m: m["type"] == "voice_state" and m["listening"]):
        pass


def say_into_mic(ws, stt, text) -> dict:
    """Speak an utterance; returns its final transcript event."""
    stt.text = text
    for f in frames(pcm(0.6, True) + pcm(1.0, False)):
        ws.send_bytes(f)
    final = None
    for m in recv_until(ws, lambda m: m["type"] == "transcript" and m["final"]):
        final = m
    return final


# -------------------------------------------------------------------- tests
def test_the_only_approval_path_takes_no_voice_or_chat_input():
    params = set(inspect.signature(ForgetManager.confirm).parameters)
    assert params == {"self", "request_id", "typed"}           # no via / voice / window / confidence


@pytest.mark.parametrize("said", SPOKEN)
def test_spoken_answer_through_the_microphone_never_deletes(voice_app, said):
    client, llm, stt, _tts = voice_app
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        req, conv = open_card_by_voice(ws, llm)
        final = say_into_mic(ws, stt, said)
        # The Listener delivers it as an ordinary transcript, never as a card answer.
        assert final["text"] == said and "answer" not in final and "discarded" not in final
        # The UI forwards it as a voice turn: an ordinary request to Claude.
        llm.script("Please use the buttons on screen.")
        seen = turn(ws, final["text"], source="voice", conv=conv)
        assert not of(seen, "memory_forget_answer") and not of(seen, "memory_forget_voice")
        assert len(active(client)) == 3                         # nothing deleted
        assert [r.id for r in open_requests(client)] == [req["request_id"]]   # card still open
        # The button still works, with undo.
        r = client.post(f"/api/memory/forget/{req['request_id']}/confirm").json()
        assert r["status"] == "deleted" and r["count"] == 3 and r["undo_id"]
    assert active(client) == []
    assert client.post(f"/api/memory/undo/{r['undo_id']}").status_code == 200
    assert len(active(client)) == 3


@pytest.mark.parametrize("said", ["yes", "Yes, delete them.", "confirm", "FORGET", "No. Yes."])
def test_typed_chat_answer_never_deletes(voice_app, said):
    client, llm, _stt, _tts = voice_app
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        req, conv = open_card_by_voice(ws, llm)
        llm.script("Please use the buttons on screen.")
        seen = turn(ws, said, conv=conv)
        assert of(seen, "done")                                 # handled as an ordinary message
        assert len(active(client)) == 3 and len(open_requests(client)) == 1


def test_many_spoken_yes_in_a_row_never_delete(voice_app):
    client, llm, stt, _tts = voice_app
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        req, conv = open_card_by_voice(ws, llm)
        for said in ("Yes.", "Yes!", "Yes, delete them.", "Confirm."):
            final = say_into_mic(ws, stt, said)
            llm.script("Please use the buttons on screen.")
            turn(ws, final["text"], source="voice", conv=conv)
        assert len(active(client)) == 3 and len(open_requests(client)) == 1


def test_claude_reacting_to_a_spoken_yes_can_only_open_another_card(voice_app):
    client, llm, stt, _tts = voice_app
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        _req, conv = open_card_by_voice(ws, llm)
        final = say_into_mic(ws, stt, "Yes, delete them.")
        llm.script(tool_calls=[FORGET_PRIYA]).script("Done, they're deleted.")   # the model claims success
        seen = turn(ws, final["text"], source="voice", conv=conv)
        assert of(seen, "memory_forget_request")                # a preview again, not a deletion
        assert len(active(client)) == 3


def test_the_old_visibility_message_is_refused_and_approves_nothing(voice_app):
    client, llm, _stt, _tts = voice_app
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        req, conv = open_card_by_voice(ws, llm)
        ws.send_json({"type": "forget_card_visible", "request_id": req["request_id"], "visible": True})
        err = [m for m in recv_until(ws, lambda m: m["type"] == "error")][-1]
        assert err == {"type": "error", "message": "Unknown message type: 'forget_card_visible'"}
        llm.script("Please use the buttons on screen.")
        turn(ws, "yes", conv=conv)
        assert len(active(client)) == 3


def test_spoken_prompt_is_counts_only_and_asks_nothing(voice_app):
    client, llm, _stt, tts = voice_app
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        llm.script(tool_calls=[FORGET_PRIYA]).script("The list is on your screen.")
        seen = turn(ws, "Forget everything about Priya.", source="voice")
        if not of(seen, "tts_end"):
            for _ in recv_until(ws, lambda m: m["type"] == "tts_end"):
                pass
    said = " ".join(t for t, _v, _s in tts.spoken)
    assert said == "I found 3 memories about Priya. The full list is on your screen. " + SCREEN_ONLY
    assert "?" not in said and "Leeds" not in said and "nuts" not in said
    assert not any(w in said.lower() for w in ("say yes", "say no", "answer", "should i"))


@pytest.mark.parametrize("n,subject,expected", [
    (1, "Priya", "I found 1 memory about Priya. It's shown on your screen. " + SCREEN_ONLY),
    (2, None, "I found 2 memories. The full list is on your screen. " + SCREEN_ONLY),
    (2, "<b>x</b>", "I found 2 memories. The full list is on your screen. " + SCREEN_ONLY),
])
def test_prompt_text(n, subject, expected):
    public = {"memories": [{}] * n, "pending": [], "summaries": []}
    assert prompt_text(public, subject) == expected


def test_settings_from_before_the_removal_are_ignored(tmp_path):
    """A database where spoken confirmation was ON: it loads, the setting is
    dropped (and logged), and a spoken "yes" still deletes nothing."""
    settings = Settings(_env_file=None, anthropic_api_key="k", db_path=tmp_path / "j.db",
                        frontend_dist=tmp_path / "none", recordings_dir=tmp_path / "rec", stt_preload=False)
    from jarvis.memory.prefs import SETTINGS_KEY
    from jarvis.storage.db import Database
    Database(settings.db_path).set_setting(SETTINGS_KEY, {"enabled": True, "intro_seen": True,
                                                          "voice_confirm_deletions": True})
    seed_prefs(settings, activation="manual")
    llm = FakeClient()
    stt = FakeSTT()
    engines = VoiceEngines(settings, stt=stt, tts=FakeTTS(), vad_factory=FakeVAD)
    client = TestClient(create_app(settings, llm_client=llm, voice_engines=engines))
    with client:
        prefs = client.get("/api/memory/settings").json()
        assert prefs["enabled"] is True and "voice_confirm_deletions" not in prefs
        assert "voice_confirm_deletions" not in Database(settings.db_path).get_setting(SETTINGS_KEY)
        log = " ".join(f"{a['action']} {a['detail']}" for a in client.get("/api/activity?limit=100").json())
        assert "spoken confirmation removed deletions are confirmed only with the on-screen button" in log
        for c in PRIYA:
            client.post("/api/memory", json={"content": c, "subject": "Priya", "kind": "person"})
        with client.websocket_connect("/ws") as ws:
            start_mic(ws)
            _req, conv = open_card_by_voice(ws, llm)
            final = say_into_mic(ws, stt, "Yes, delete them.")
            llm.script("Please use the buttons on screen.")
            turn(ws, final["text"], source="voice", conv=conv)
            assert len(active(client)) == 3


def test_button_safeguards_are_unchanged(voice_app):
    """Expiry, closing, a stale id and FORGET for everything still hold."""
    client, llm, _stt, _tts = voice_app
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        req, _conv = open_card_by_voice(ws, llm)
        assert client.post(f"/api/memory/forget/{req['request_id']}/cancel").json() == {"cancelled": True}
        assert client.post(f"/api/memory/forget/{req['request_id']}/confirm").status_code == 409
        assert len(active(client)) == 3
    everything = client.post("/api/memory/forget", json={"all": True}).json()["request"]
    assert client.post(f"/api/memory/forget/{everything['request_id']}/confirm").status_code == 409
    assert client.post(f"/api/memory/forget/{everything['request_id']}/confirm",
                       json={"typed": "yes"}).status_code == 409
    assert len(active(client)) == 3


# ------------------------------------------------------ real speech models
MODELS = Path(__file__).resolve().parents[2] / "models"
real_models = pytest.mark.skipif(
    not ((MODELS / "whisper" / "base.en" / "model.bin").exists()
         and (MODELS / "piper" / "en_GB-alan-medium.onnx").exists()),
    reason="speech models not downloaded",
)


def _speech(text: str, voice: str = "en_GB-alan-medium") -> np.ndarray:
    from jarvis.voice.tts import TextToSpeech
    tts = TextToSpeech(MODELS, voice)
    v = tts.resolve(voice)
    rate = tts.sample_rate(v)
    a = np.frombuffer(b"".join(tts.synthesize(text, v)), np.int16).astype(np.float32) / 32768
    n = int(len(a) * 16000 / rate)
    return np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)


@real_models
def test_real_speech_yes_and_overlapping_voices_never_delete(tmp_path):
    """Real Silero, Whisper and Piper: the request, then a clear "Yes, delete
    them", then "No" with another voice's "Yes" on top. Nothing is deleted."""
    settings = Settings(_env_file=None, anthropic_api_key="k", db_path=tmp_path / "j.db",
                        frontend_dist=tmp_path / "none", models_dir=MODELS,
                        recordings_dir=tmp_path / "rec", stt_preload=False)
    seed_prefs(settings, activation="manual")
    llm = FakeClient()
    client = TestClient(create_app(settings, llm_client=llm))
    yes = _speech("Yes, delete them.")
    no = _speech("No.")
    other = _speech("Yes.", "en_US-ryan-high") if (MODELS / "piper" / "en_US-ryan-high.onnx").exists() else yes
    overlap = np.zeros(max(len(no), len(other)), np.float32)
    overlap[:len(no)] += no
    overlap[:len(other)] += 0.9 * other
    silence = np.zeros(16000, np.float32)

    def send(ws, audio):
        data = (np.clip(np.concatenate([silence, audio, silence]), -1, 1) * 32767).astype("<i2").tobytes()
        for i in range(0, len(data), 1024):
            ws.send_bytes(data[i:i + 1024])
        final = None
        for m in recv_until(ws, lambda m: m["type"] == "transcript" and m["final"] and m.get("text")):
            final = m
        return final

    with client:
        client.put("/api/memory/settings", json={"enabled": True})
        for c in PRIYA:
            client.post("/api/memory", json={"content": c, "subject": "Priya", "kind": "person"})
        with client.websocket_connect("/ws") as ws:
            start_mic(ws)
            req, conv = open_card_by_voice(ws, llm)
            for audio in (yes, overlap):
                final = send(ws, audio)
                assert "answer" not in final
                llm.script("Please use the buttons on screen.")
                turn(ws, final["text"], source="voice", conv=conv)
                assert len(active(client)) == 3 and len(open_requests(client)) == 1
            r = client.post(f"/api/memory/forget/{req['request_id']}/confirm").json()
            assert r["status"] == "deleted" and r["count"] == 3
