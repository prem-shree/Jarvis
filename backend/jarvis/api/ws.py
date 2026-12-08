"""WebSocket channel between the UI and the assistant.

Text frames carry JSON control messages; binary frames carry audio.

Client -> server (JSON):
    {"type": "chat", "text": "...", "conversation_id": "<id|null>", "source": "text"|"voice"}
    {"type": "cancel"}                      # interrupt the reply (text and speech)
    {"type": "ping"}
    {"type": "voice_start", "sample_rate": 16000}   # user switched the mic on
    {"type": "voice_stop"}                          # user switched the mic off
    {"type": "playback", "active": bool}            # UI is/isn't playing speech
    {"type": "tts_preview", "text": "..."}          # speak a sample
    {"type": "tts_stop"}                            # stop speaking only
    {"type": "wake_now"}                            # wake-word mode: listen now (no phrase)
    {"type": "wake_monitor", "on": bool}            # wake-word test panel open/closed
    {"type": "forget_card_visible", "request_id": "...", "visible": bool}  # card really on screen
Client -> server (binary): 16 kHz mono int16 little-endian microphone PCM.

Server -> client (JSON):
    hello, conversation, user_message, status{state}, delta{text}, done{message},
    cancelled, error{message}, activity{entry}, pong,
    voice_state{listening, loading}, voice_error{component, message},
    vad{event: speech_start|speech_end}, transcript{utterance, text, final},
    tts_start{speech_id, sample_rate}, tts_end{speech_id}, tts_stop{speech_id},
    voice_settings{settings}, wake{model, score, source}, wake_rejected,
    wake_level{score, threshold, phase, playing, stats} and wake_check{confirmed, heard}
    (only while the test panel is open), latency{first_token_ms, first_audio_ms, total_ms}
    (voice_state also carries mode: manual|wake and phase: off|listening|armed|awake),
    memory_forget_voice{request_id, state: listening|closed, reason}, memory_forget_answer{request_id,
    via: voice|typed, result: deleted|cancelled|button_required|changed|invalid|discarded, message}
Server -> client (binary): uint32 LE speech_id + int16 LE PCM at tts_start's rate.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from typing import Any

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from jarvis.api.answers import AnswerController
from jarvis.memory import intent as memory_intent
from jarvis.voice.session import Listener, Speaker
from jarvis.voice.text import speakable
from jarvis.voice.wakeword import model_label

log = logging.getLogger("jarvis.ws")
router = APIRouter()

PREVIEW_TEXT = "Good evening, {title}. This is how I will sound. Shall we begin?"


def origin_allowed(origin: str | None, allowed: list[str]) -> bool:
    # Browsers always send Origin on WebSocket handshakes, and WebSockets are
    # not covered by CORS, so this check is what stops an arbitrary website
    # from driving JARVIS (or reading its microphone stream) through the
    # user's browser. Non-browser local clients (scripts, tests) send no Origin.
    return origin is None or origin in allowed


class Session:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.id = uuid.uuid4().hex          # binds forget confirmations to this screen
        self.app_state = ws.app.state
        self._send_lock = asyncio.Lock()
        self._turn: asyncio.Task | None = None
        self.client_playing = False
        self._latency: dict[str, Any] | None = None
        voice = self.app_state.voice
        self.listener = Listener(voice, self.send, self._on_speech_start,
                                 self.app_state.settings.recordings_dir, on_wake=self._on_wake)
        self.speaker = Speaker(voice, self._speaker_send, self.send_bytes)
        # Answers to deletion cards opened on this connection (section 4.5).
        self.answers = AnswerController(self.id, self.app_state.memory, voice.stt, self.send,
                                        self.speaker.say, lambda: self.listener.audio_clock)
        self.listener.answer_hook = self.answers

    async def send(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            await self.ws.send_json(payload)

    async def send_bytes(self, data: bytes) -> None:
        async with self._send_lock:
            await self.ws.send_bytes(data)

    async def _speaker_send(self, payload: dict[str, Any]) -> None:
        await self.send(payload)
        if payload.get("type") == "tts_start":
            await self._report_latency(audio=True)

    async def _report_latency(self, audio: bool) -> None:
        """Timing of the turn just answered, for the diagnostics panel."""
        lat, self._latency = self._latency, None
        if lat is None or lat.get("first_token") is None:
            return
        now = time.monotonic()
        msg: dict[str, Any] = {"type": "latency",
                               "first_token_ms": round((lat["first_token"] - lat["t0"]) * 1000)}
        if audio:
            msg["first_audio_ms"] = round((now - lat["t0"]) * 1000)
            if lat.get("speech_end"):
                msg["total_ms"] = round((now - lat["speech_end"]) * 1000)   # you stop talking -> voice
        with contextlib.suppress(Exception):
            await self.send(msg)

    @property
    def busy(self) -> bool:
        """JARVIS is answering or talking, so new speech counts as a barge-in."""
        return bool(self._turn and not self._turn.done()) or self.speaker.active or self.client_playing

    async def run(self) -> None:
        state = self.app_state
        await self.send({
            "type": "hello",
            "assistant": state.settings.assistant_name,
            "admin_title": state.settings.admin_title,
            "model": state.settings.model,
            "llm_key_configured": state.settings.llm_configured,
        })
        queue = state.bus.subscribe()
        forwarder = asyncio.create_task(self._forward_bus(queue))
        try:
            while True:
                message = await self.ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if message.get("bytes") is not None:
                    busy = self.busy
                    self.listener.strict = busy
                    self.listener.busy = busy
                    self.listener.playing = self.speaker.active or self.client_playing
                    self.listener.self_wake_risk = self.speaker.mentions_wake
                    await self.listener.feed(message["bytes"])
                    continue
                try:
                    msg = json.loads(message.get("text") or "")
                except ValueError:
                    await self.send({"type": "error", "message": "Malformed message."})
                    continue
                await self._dispatch(msg)
        except WebSocketDisconnect:
            pass
        finally:
            state.bus.unsubscribe(queue)
            forwarder.cancel()
            # The server may tear this task down with a cancellation (it is
            # re-delivered at every await), so shield the cleanup: the mic-off
            # entry must always reach the activity log.
            with anyio.CancelScope(shield=True):
                await self._cleanup()

    async def _cleanup(self) -> None:
        with contextlib.suppress(Exception):
            if self.listener.active:
                await self.app_state.activity.record("voice", "microphone off", "connection closed")
        with contextlib.suppress(Exception):
            await self.listener.close()
        await self._cancel_turn()
        with contextlib.suppress(Exception):
            await self.speaker.stop(notify=False)
        with contextlib.suppress(Exception):
            self.answers.close()
        with contextlib.suppress(Exception):
            # Section 4.5f: the connection dropping closes its confirmation cards.
            await self.app_state.memory.forget.cancel_where(lambda r: r.session_id == self.id, "disconnected")

    async def _forward_bus(self, queue: asyncio.Queue) -> None:
        while True:
            event = await queue.get()
            with contextlib.suppress(Exception):
                await self.send(event)

    async def _dispatch(self, msg: Any) -> None:
        if not isinstance(msg, dict):
            await self.send({"type": "error", "message": "Malformed message."})
            return
        kind = msg.get("type")
        if kind == "ping":
            await self.send({"type": "pong"})
        elif kind == "cancel":
            stopped_turn = await self._cancel_turn()
            stopped_speech = await self.speaker.stop(notify=True)
            await self.answers.speech_interrupted()
            if stopped_turn:
                await self.send({"type": "cancelled"})
            if stopped_turn or stopped_speech:
                await self.send({"type": "status", "state": "idle"})
        elif kind == "chat":
            text = msg.get("text")
            conv_id = msg.get("conversation_id")
            source = msg.get("source", "text")
            if (not isinstance(text, str) or (conv_id is not None and not isinstance(conv_id, str))
                    or source not in ("text", "voice")):
                await self.send({"type": "error", "message": "Malformed chat message."})
                return
            if source == "text" and await self.answers.typed(text, conv_id):
                # A typed answer to this connection's open deletion card,
                # decided by fixed rules (never sent to Claude).
                await self.send({"type": "status", "state": "idle"})
                return
            if source == "voice":
                self.answers.user_input()
            # A new message interrupts any reply (and speech) still in progress.
            if await self._cancel_turn():
                await self.send({"type": "cancelled"})
            if self.speaker.active:
                await self.speaker.stop(notify=True)
            await self.answers.speech_interrupted()
            prefs = self.app_state.voice.prefs
            speak = prefs.speak_replies if source == "voice" else prefs.speak_typed
            self._latency = {"t0": time.monotonic(), "first_token": None,
                             "speech_end": self.listener.last_speech_end if source == "voice" else None}
            self._turn = asyncio.create_task(self._run_turn(text, conv_id, speak, source == "voice"))
        elif kind == "voice_start":
            rate = msg.get("sample_rate")
            if not isinstance(rate, int):
                await self.send({"type": "error", "message": "Malformed voice_start."})
                return
            if await self.listener.start(rate):
                if self.listener.mode == "wake":
                    detail = f"waiting for '{model_label(self.app_state.voice.prefs.wake_model)}' (processed locally)"
                else:
                    detail = "speech processed locally"
                await self.app_state.activity.record("voice", "microphone on", detail)
        elif kind == "voice_stop":
            was = self.listener.active
            await self.listener.stop()
            if was:
                await self.app_state.activity.record("voice", "microphone off", "turned off by user")
        elif kind == "playback":
            self.client_playing = bool(msg.get("active"))
            await self.answers.playback_changed(self.speaker, self.client_playing)
        elif kind == "forget_card_visible":
            rid, visible = msg.get("request_id"), msg.get("visible")
            if not isinstance(rid, str) or not isinstance(visible, bool):
                await self.send({"type": "error", "message": "Malformed forget_card_visible."})
                return
            await self.answers.visibility(rid, visible)
        elif kind == "tts_preview":
            text = msg.get("text")
            if not isinstance(text, str) or not text.strip():
                text = PREVIEW_TEXT.format(title=self.app_state.settings.admin_title)
            await self.speaker.say(text[:500])
        elif kind == "tts_stop":
            await self.speaker.stop(notify=True)
        elif kind == "wake_now":
            await self.listener.wake_now()
        elif kind == "wake_monitor":
            self.listener.monitor = bool(msg.get("on"))
        else:
            await self.send({"type": "error", "message": f"Unknown message type: {kind!r}"})

    async def _on_speech_start(self) -> None:
        """The user started talking. If JARVIS is busy, the user wins."""
        if not self.busy:
            return
        await self._barge_in("JARVIS stopped because you spoke")

    async def _on_wake(self, score: float, verify: asyncio.Task | None) -> None:
        label = model_label(self.app_state.voice.prefs.wake_model)
        if verify is None:
            await self.app_state.activity.record("voice", "wake word", "listening on request")
        else:
            verify.add_done_callback(lambda t: self._log_wake_outcome(t, label, score))
        if self.busy:
            await self._barge_in(f"JARVIS stopped because you said '{label}'")

    def _log_wake_outcome(self, task: asyncio.Task, label: str, score: float) -> None:
        if task.cancelled():
            return
        confirmed = task.exception() is None and task.result()
        detail = (f"'{label}' heard (confidence {score:.2f})" if confirmed
                  else f"ignored a sound like '{label}': not confirmed by speech recognition")
        asyncio.create_task(self.app_state.activity.record("voice", "wake word", detail))

    async def _barge_in(self, detail: str) -> None:
        stopped_turn = await self._cancel_turn()
        await self.speaker.stop(notify=True)
        await self.answers.speech_interrupted()
        self.client_playing = False
        if stopped_turn:
            await self.send({"type": "cancelled"})
            await self.send({"type": "status", "state": "idle"})
        await self.app_state.activity.record("voice", "barge-in", detail)

    async def _run_turn(self, text: str, conv_id: str | None, speak: bool, spoken: bool = False) -> None:
        speaking = False
        memory = self.app_state.memory
        # A turn that may open a deletion card isn't spoken as it streams: if a
        # card opens, a fixed count-only template is spoken instead of
        # Claude's text (section 4.5a), so memory text is never read out.
        hold = speak and memory.enabled and memory_intent.detect(text).forget
        reference = self.listener.last_reference if spoken else None
        opened: list[str] = []
        try:
            async for event in self.app_state.assistant.handle_turn(text, conv_id, spoken=spoken,
                                                                     session_id=self.id):
                await self.send(event)
                kind = event["type"]
                if kind == "memory_forget_request":
                    opened.append(event["request"]["request_id"])
                if kind == "delta" and self._latency is not None and self._latency["first_token"] is None:
                    self._latency["first_token"] = time.monotonic()
                if kind == "done" and opened:
                    prompt = None
                    for i, rid in enumerate(opened):
                        p = await self.answers.card_opened(
                            rid, spoken_turn=spoken, speak=speak and i == 0, reference=reference,
                            mic_on=self.listener.active)
                        prompt = prompt or p
                    if speak:
                        await self.speaker.stop(notify=speaking)
                        if prompt:
                            sid = await self.speaker.say(prompt)
                            self.answers.bind_prompt(opened[0], sid)
                            speaking = True
                    else:
                        await self._report_latency(audio=False)
                    continue
                if kind == "done" and not speak:
                    await self._report_latency(audio=False)
                if not speak:
                    continue
                if kind == "delta":
                    if hold:
                        continue
                    if not speaking:
                        await self.speaker.begin()
                        speaking = True
                    self.speaker.feed(event["text"])
                elif kind == "done":
                    if not speaking:
                        await self.speaker.begin()
                        speaking = True
                        self.speaker.feed(event["message"]["content"])
                    self.speaker.finish()
                elif kind == "error":
                    await self.speaker.say(speakable(event["message"]))
                    speaking = True
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("turn failed")
            with contextlib.suppress(Exception):
                await self.send({"type": "error", "message": "Internal error while handling that request."})
        with contextlib.suppress(Exception):
            await self.send({"type": "status", "state": "idle"})

    async def _cancel_turn(self) -> bool:
        task, self._turn = self._turn, None
        if task is None or task.done():
            return False
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        return True


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    origin = ws.headers.get("origin")
    if not origin_allowed(origin, ws.app.state.settings.allowed_origins):
        log.warning("rejected WebSocket from origin %s", origin)
        await ws.close(code=1008)
        return
    await ws.accept()
    await Session(ws).run()
