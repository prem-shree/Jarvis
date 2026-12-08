"""Milestone 2b: answering a deletion card by voice or by typing, end to end
over the WebSocket (fake speech engines; real VAD logic and timing).

Every rejected case asserts that nothing was deleted and that the on-screen
button still works afterwards.
"""

import asyncio
import threading

import numpy as np
import pytest

from jarvis.memory import voice_confirm as vc
from tests.test_voice_ws import make_client, recv_until
from tests.voice_fakes import frames

REQUEST = "Forget everything about Priya"


def voiced(seconds, hz=130.0, amp=0.3):
    n = int(16000 * seconds)
    x = (np.sin(2 * np.pi * hz * np.arange(n) / 16000) * amp).astype(np.float32)
    return (x * 32767).astype("<i2").tobytes()


def silence(seconds):
    return b"\x00\x00" * int(16000 * seconds)


def send_audio(ws, data):
    for f in frames(data):
        ws.send_bytes(f)


@pytest.fixture
def app(settings, fake_client):
    client, engines = make_client(settings, fake_client)
    with client:
        yield client, engines, fake_client


def setup_memory(client, voice=True, n=3):
    body = {"enabled": True}
    if voice:
        body |= {"voice_confirm_deletions": True, "voice_confirm_acknowledged": True}
    assert client.put("/api/memory/settings", json=body).status_code == 200
    for i in range(n):
        client.post("/api/memory", json={"content": f"Priya fact {i}.", "subject": "Priya", "kind": "person"})


def count(client):
    return len(client.get("/api/memory", params={"limit": 1000}).json()["items"])


def start_mic(ws):
    ws.receive_json()
    ws.send_json({"type": "voice_start", "sample_rate": 16000})
    recv_until(ws, lambda m: m["type"] == "voice_state" and m["listening"])


def open_card(ws, engines, llm, *, visible=True, play=True, spoken=True, request=REQUEST):
    """Ask to forget (by voice), get the card and the spoken prompt."""
    llm.script(tool_calls=[("forget", {"ids": [], "about": "Priya"})]).script("Sure — here it is.")
    if spoken:
        engines.stt.text = request
        send_audio(ws, silence(0.5) + voiced(0.8) + silence(1.0))
        final, _ = recv_until(ws, lambda m: m["type"] == "transcript" and m["final"])
        assert final["text"] == request
        engines.stt.text = "what time is it"
    ws.send_json({"type": "chat", "text": request, "conversation_id": None,
                  "source": "voice" if spoken else "text"})
    card, seen = recv_until(ws, lambda m: m["type"] == "memory_forget_request")
    rid = card["request"]["request_id"]
    conv = next(m for m in seen if m["type"] == "conversation")["conversation"]["id"]
    if visible:
        ws.send_json({"type": "forget_card_visible", "request_id": rid, "visible": True})
    more = []
    if spoken:
        _, more = recv_until(ws, lambda m: m["type"] == "tts_end")
    else:
        recv_until(ws, lambda m: m["type"] == "status" and m["state"] == "idle")
    if play and spoken:
        ws.send_json({"type": "playback", "active": True})
        ws.send_json({"type": "playback", "active": False})
    return rid, conv, seen + more


def answer(ws, seconds=0.6, before=2.2, **kw):
    send_audio(ws, silence(before) + voiced(seconds, **kw) + silence(1.0))
    return recv_until(ws, lambda m: m["type"] in ("memory_forget_answer",)
                      or (m["type"] == "transcript" and m["final"]))


def listening(ws):
    return recv_until(ws, lambda m: m["type"] == "memory_forget_voice")[0]


def spoken_text(engines):
    return " ".join(t for t, *_ in engines.tts.spoken)


def last_spoken(engines, ws=None):
    if ws is not None:
        recv_until(ws, lambda m: m["type"] == "tts_end")
    return spoken_text(engines)


def confirm_button(client, rid):
    return client.post(f"/api/memory/forget/{rid}/confirm")


# ---------------------------------------------------------------- off by default
def test_voice_confirmation_is_off_by_default(app):
    client, engines, llm = app
    assert client.get("/api/memory/settings").json()["voice_confirm_deletions"] is False
    setup_memory(client, voice=False)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        spoken = [t for t, *_ in engines.tts.spoken]
        assert "".join(spoken[-3:]).endswith("Please use the Confirm or Cancel button on screen.")
        assert "Sure" not in "".join(spoken)                 # Claude's text isn't spoken
        engines.stt.text = "yes"
        msg, seen = answer(ws)
        assert msg["type"] == "transcript" and msg["text"] == "yes"       # just an ordinary utterance
        assert not any(m["type"] == "memory_forget_voice" for m in seen)
        assert count(client) == 3
        assert confirm_button(client, rid).json()["status"] == "deleted"   # the button works


def test_enabling_needs_the_explanation_dialog(app):
    client, *_ = app
    r = client.put("/api/memory/settings", json={"voice_confirm_deletions": True})
    assert r.status_code == 403
    assert client.get("/api/memory/settings").json()["voice_confirm_deletions"] is False


# --------------------------------------------------------------------- accepted
@pytest.mark.parametrize("said", ["yes", "Yes, please.", "Yes, delete them.", "Confirm.", "forget them"])
def test_accepted_answer_deletes_and_offers_undo(app, said):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        spoken = "".join(t for t, *_ in engines.tts.spoken)
        assert "I found 3 memories about Priya" in spoken and "Should I remove them?" in spoken
        assert listening(ws)["state"] == "listening"
        engines.stt.detailed = [said, said]
        msg, seen = answer(ws)
        assert msg["type"] == "memory_forget_answer" and msg["result"] == "deleted", msg
        assert msg["undo_id"] and msg["count"] == 3
        recv_until(ws, lambda m: m["type"] == "tts_end")
        heard = spoken_text(engines)
        assert heard.endswith("Done. 3 memories deleted. You can undo on screen for 10 seconds.")
        assert said.lower().strip(".") not in heard.lower().split("should i remove them?")[-1]
    assert count(client) == 0
    log = [a for a in client.get("/api/activity").json() if a["action"] == "forget confirmed"]
    assert "by voice, confidence" in log[0]["detail"]


# --------------------------------------------------------------------- rejected
def rejected(client, ws, rid, msg):
    """Nothing deleted, the window is gone for good, and the button still works."""
    assert count(client) == 3
    assert client.app.state.memory.forget.requests[rid].voice.closed
    return confirm_button(client, rid).json()["status"] == "deleted"


@pytest.mark.parametrize("decodes,reason", [
    ([("yes", -0.6, 0.02), "yes"], "low_confidence"),
    ([("yes", -0.1, 0.5), "yes"], "no_speech"),
    (["yes", "that's"], "decodes_disagree"),
    (["yes", "no"], "decodes_disagree"),
    (["yes but keep the first one"], "mixed"),
    (["I think so"], "ambiguous"),
    (["hmm yes"], "ambiguous"),
    (["no delete them"], "mixed"),
    (["don't delete them"], "mixed"),
])
def test_uncertain_or_mixed_answers_need_the_button(app, decodes, reason):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        engines.stt.detailed = list(decodes)
        msg, _ = answer(ws)
        assert msg["type"] == "memory_forget_answer" and msg["result"] == "button_required", msg
        assert msg["reason"] == reason
        assert last_spoken(engines, ws).endswith(vc.UNCERTAIN_TEXT)
        # Never retried: a following clear "yes" is an ordinary utterance.
        engines.stt.detailed = ["yes", "yes"]
        engines.stt.text = "yes"
        msg, _ = answer(ws)
        assert msg["type"] == "transcript" and msg["text"] == "yes"
        assert rejected(client, ws, rid, msg)


@pytest.mark.parametrize("kind", ["too_long", "multiple_segments", "loudness", "pitch", "prior_speech",
                                  "echo_tail"])
def test_signal_checks_need_the_button(app, kind):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        engines.stt.detailed = ["yes", "yes"]
        if kind == "too_long":
            msg, _ = answer(ws, seconds=2.8)
        elif kind == "multiple_segments":
            send_audio(ws, silence(2.2) + voiced(0.4) + silence(0.45) + voiced(0.4) + silence(1.0))
            msg, _ = recv_until(ws, lambda m: m["type"] == "memory_forget_answer")
        elif kind == "loudness":
            msg, _ = answer(ws, amp=0.06)            # about 14 dB quieter than the request
        elif kind == "pitch":
            msg, _ = answer(ws, hz=300.0)            # far from the request's 130 Hz
        elif kind == "prior_speech":
            burst = voiced(0.07) + silence(0.25)     # too short to be an utterance, but speech-like
            send_audio(ws, silence(1.0) + burst * 3)
            msg, _ = answer(ws, before=0.3)
        else:
            msg, _ = answer(ws, before=0.4)          # starts inside JARVIS's 1 s echo tail
        assert msg["type"] == "memory_forget_answer" and msg["result"] == "button_required", (kind, msg)
        assert msg["reason"] == {"too_long": "too_long", "multiple_segments": "multiple_segments",
                                 "loudness": "loudness_mismatch", "pitch": "pitch_mismatch",
                                 "prior_speech": "speech_before_answer",
                                 "echo_tail": "overlap_playback"}[kind], msg
        assert rejected(client, ws, rid, msg)


def test_answer_during_the_prompt_is_not_an_answer(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm, play=False)
        ws.send_json({"type": "playback", "active": True})      # the prompt is still playing
        engines.stt.text = "yes"
        msg, seen = answer(ws, before=0.1)
        assert msg["type"] == "transcript" and msg["text"] == "yes"
        ws.send_json({"type": "playback", "active": False})
        ws.send_json({"type": "ping"})
        _, seen = recv_until(ws, lambda m: m["type"] == "pong")
        assert not any(m["type"] == "memory_forget_voice" and m["state"] == "listening" for m in seen)
        assert client.app.state.memory.forget.requests[rid].voice.reason == "prompt_interrupted"
        assert rejected(client, ws, rid, msg)


def test_window_expires_after_30_seconds(app, monkeypatch):
    monkeypatch.setattr(vc, "WINDOW_S", 0.3)
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        closed = listening(ws)
        assert closed["state"] == "closed" and closed["reason"] == "timeout"
        engines.stt.text = "yes"
        msg, _ = answer(ws)
        assert msg["type"] == "transcript" and msg["text"] == "yes"
        assert rejected(client, ws, rid, msg)


def test_card_not_visible_means_no_window(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm, visible=False)
        closed = listening(ws)
        assert closed["state"] == "closed" and closed["reason"] == "card_hidden"
        engines.stt.text = "yes"
        assert last_spoken(engines, ws).endswith(vc.HIDDEN_TEXT)
        msg, _ = answer(ws)
        assert msg["type"] == "transcript"
        assert rejected(client, ws, rid, msg)


def test_card_hidden_while_listening_closes_the_window(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        ws.send_json({"type": "forget_card_visible", "request_id": rid, "visible": False})
        assert listening(ws)["reason"] == "card_hidden"
        engines.stt.text = "yes"
        msg, _ = answer(ws)
        assert msg["type"] == "transcript"
        assert rejected(client, ws, rid, msg)


def test_another_connection_cannot_answer(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws, client.websocket_connect("/ws") as other:
        start_mic(ws)
        start_mic(other)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        engines.stt.text = "yes"
        msg, _ = answer(other)
        assert msg["type"] == "transcript" and msg["text"] == "yes"
        assert count(client) == 3
        assert confirm_button(client, rid).json()["status"] == "deleted"


def test_a_different_request_closes_the_window_and_is_handled_normally(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        engines.stt.detailed = ["What's the weather tomorrow?"]
        msg, _ = answer(ws)
        assert msg["type"] == "transcript" and msg["text"] == "What's the weather tomorrow?"
        assert client.app.state.memory.forget.requests[rid].voice.reason == "different_request"
        assert rejected(client, ws, rid, msg)


def test_plain_cancel_by_voice(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        engines.stt.detailed = [("no", -0.8, 0.1), "no"]          # lower confidence is fine for a cancel
        msg, _ = answer(ws)
        assert msg["result"] == "cancelled"
        assert last_spoken(engines, ws).endswith(vc.CANCELLED_TEXT)
    assert count(client) == 3
    assert confirm_button(client, rid).status_code == 409
    assert any(a["action"] == "forget cancelled" and "by voice" in a["detail"]
               for a in client.get("/api/activity").json())


def test_yes_transcribed_while_the_card_closes_is_discarded(app):
    client, engines, llm = app
    setup_memory(client)
    gate = threading.Event()
    engines.stt.detailed_gate = gate
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        engines.stt.detailed = ["yes", "yes"]
        send_audio(ws, silence(2.2) + voiced(0.6) + silence(1.0))
        recv_until(ws, lambda m: m["type"] == "vad" and m["event"] == "speech_end")
        assert client.post(f"/api/memory/forget/{rid}/cancel").status_code == 200   # × on the card
        gate.set()
        msg, _ = recv_until(ws, lambda m: m["type"] == "memory_forget_answer")
        assert msg["result"] == "discarded"
    assert count(client) == 3


def test_turning_voice_confirmation_off_closes_the_window(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        client.put("/api/memory/settings", json={"voice_confirm_deletions": False})
        assert listening(ws)["reason"] == "disabled"
        engines.stt.text = "yes"
        msg, _ = answer(ws)
        assert msg["type"] == "transcript"
        assert rejected(client, ws, rid, msg)


def test_closing_the_card_in_any_way_invalidates_it(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm)
        listening(ws)
        client.put("/api/memory/settings", json={"enabled": False})       # memory off
        assert listening(ws)["reason"] == "card_closed"
        assert confirm_button(client, rid).status_code == 409
    client.put("/api/memory/settings", json={"enabled": True})
    assert count(client) == 3


def test_new_request_for_the_same_items_gets_a_new_id_and_window(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        old, _, _ = open_card(ws, engines, llm)
        listening(ws)
        client.post(f"/api/memory/forget/{old}/cancel")
        new, _, _ = open_card(ws, engines, llm)
        assert new != old
        assert listening(ws)["state"] == "listening"
        engines.stt.detailed = ["yes", "yes"]
        msg, _ = answer(ws)
        assert msg["result"] == "deleted" and msg["request_id"] == new
    assert confirm_button(client, old).status_code == 409


def test_typed_turn_has_no_voice_window(app):
    client, engines, llm = app
    setup_memory(client)
    with client.websocket_connect("/ws") as ws:
        start_mic(ws)
        rid, _, _ = open_card(ws, engines, llm, spoken=False)
        assert client.app.state.memory.forget.requests[rid].voice is None


# ------------------------------------------------------------------ typed answers
def typed(ws, text, conv):
    ws.send_json({"type": "chat", "text": text, "conversation_id": conv, "source": "text"})
    return recv_until(ws, lambda m: m["type"] in ("memory_forget_answer", "done"))[0]


@pytest.mark.parametrize("voice", [False, True])
def test_typed_yes_confirms_when_the_card_is_visible(app, voice):
    client, engines, llm = app
    setup_memory(client, voice=voice)
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        rid, conv, _ = open_card(ws, engines, llm, spoken=False)
        n_calls = len(llm.calls)
        msg = typed(ws, "Yes, delete them.", conv)
        assert msg["type"] == "memory_forget_answer" and msg["result"] == "deleted" and msg["undo_id"]
        assert len(llm.calls) == n_calls                       # never sent to Claude
    assert count(client) == 0
    log = [a for a in client.get("/api/activity").json() if a["action"] == "forget confirmed"]
    assert "by typing" in log[0]["detail"]


@pytest.mark.parametrize("text,result", [("no", "cancelled"), ("Cancel.", "cancelled"),
                                         ("yes but keep the first one", "button_required"),
                                         ("no, delete them", "button_required")])
def test_typed_cancel_and_ambiguous(app, text, result):
    client, engines, llm = app
    setup_memory(client, voice=False)
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        rid, conv, _ = open_card(ws, engines, llm, spoken=False)
        assert typed(ws, text, conv)["result"] == result
        # One typed answer only: a "yes" afterwards goes to Claude, who can't confirm.
        llm.script("Please use the button.")
        assert typed(ws, "yes", conv)["type"] == "done"
    assert count(client) == 3


def test_typed_yes_without_visible_card_or_in_another_conversation_does_nothing(app):
    client, engines, llm = app
    setup_memory(client, voice=False)
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        rid, conv, _ = open_card(ws, engines, llm, spoken=False, visible=False)
        llm.script("OK.")
        assert typed(ws, "yes", conv)["type"] == "done"
        rid2, conv2, _ = open_card(ws, engines, llm, spoken=False)
        llm.script("OK.")
        assert typed(ws, "yes", None)["type"] == "done"          # a new conversation
    assert count(client) == 3


def test_typed_yes_after_another_message_does_nothing(app):
    client, engines, llm = app
    setup_memory(client, voice=False)
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        rid, conv, _ = open_card(ws, engines, llm, spoken=False)
        llm.script("It's sunny.").script("OK.")
        assert typed(ws, "What's the weather?", conv)["type"] == "done"
        assert typed(ws, "yes", conv)["type"] == "done"
    assert count(client) == 3


# ------------------------------------------------------------------------ races
def test_close_and_confirm_race_never_deletes_after_the_close(settings):
    """1,000 rounds of a close and a confirmation arriving together."""
    from jarvis.core.activity import ActivityLogger
    from jarvis.core.events import EventBus
    from jarvis.memory.service import MemoryService
    from jarvis.storage.db import AsyncDatabase, Database

    async def main():
        db = Database(settings.db_path)
        adb = AsyncDatabase(db)
        bus = EventBus()
        svc = MemoryService(db, adb, ActivityLogger(adb, bus), bus)
        await svc.update_prefs(__import__("jarvis.memory.prefs", fromlist=["x"]).MemoryPrefsPatch(enabled=True))
        mem = await svc.add_manual("Priya lives in Leeds.", "person", "Priya", False, False)
        outcomes = set()
        for i in range(1000):
            req = await svc.forget.create(ids=[mem["id"]], session_id="s")
            w = vc.AnswerWindow(req.id, "s", "voice")
            req.voice = w
            w.state = "answering"
            first_cancel = i % 2 == 0

            async def do_cancel():
                return await svc.forget.cancel(req.id, "closed")

            async def do_confirm():
                try:
                    return await svc.forget.confirm(req.id, via="voice", session_id="s", window=w)
                except Exception as exc:
                    return exc

            if first_cancel:
                closed, confirmed = await asyncio.gather(do_cancel(), do_confirm())
            else:
                confirmed, closed = await asyncio.gather(do_confirm(), do_cancel())
            deleted = isinstance(confirmed, dict) and confirmed.get("status") == "deleted"
            assert not (closed and deleted), i
            outcomes.add("closed" if closed else "deleted")
            if deleted:
                await svc.forget.undo(confirmed["undo_id"])
        assert outcomes == {"closed", "deleted"}
        db.close() if hasattr(db, "close") else None

    asyncio.run(main())
