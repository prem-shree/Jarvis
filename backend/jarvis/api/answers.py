"""Answers to a deletion card from one browser connection (section 4.5).

The AnswerController owns the single voice window and the single typed
window of each card opened on this connection. It is deterministic: Claude
plays no part in it. The voice window opens only if spoken confirmation is
enabled, after the fixed spoken prompt has finished playing, with the card
reported visible; it covers the next utterance only and never reopens.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import numpy as np

from jarvis.memory import voice_confirm as vc
from jarvis.memory.forget import ForgetInvalid, ForgetRequest
from jarvis.voice import features
from jarvis.voice.session import AnswerHook, UtteranceFacts
from jarvis.voice.vad import SAMPLE_RATE

log = logging.getLogger("jarvis.answers")


class AnswerController(AnswerHook):
    def __init__(self, session_id: str, memory, stt, send: Callable[[dict[str, Any]], Awaitable[None]],
                 say: Callable[[str], Awaitable[int]], audio_clock: Callable[[], int],
                 clock: Callable[[], float] = time.monotonic):
        self.session_id = session_id
        self.memory = memory               # MemoryService
        self.stt = stt                     # SpeechToText (transcribe_detailed)
        self.send = send
        self.say = say                     # speak a fixed template; returns its speech id
        self.audio_clock = audio_clock
        self.clock = clock
        self.visible: dict[str, bool] = {}
        self._timers: dict[int, asyncio.TimerHandle] = {}

    # --------------------------------------------------------------- helpers
    @property
    def forget(self):
        return self.memory.forget

    def _mine(self) -> list[ForgetRequest]:
        return [r for r in self.forget.requests.values()
                if r.session_id == self.session_id and r.state == "open"]

    def _notify(self, w: vc.AnswerWindow) -> None:
        if w.kind != "voice":
            return
        t = self._timers.pop(id(w), None)
        if t:
            t.cancel()
        with contextlib.suppress(RuntimeError):
            asyncio.get_running_loop().create_task(self._safe_send(
                {"type": "memory_forget_voice", "request_id": w.request_id, "state": "closed",
                 "reason": w.reason}))

    async def _safe_send(self, msg: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):
            await self.send(msg)

    def _window(self, req: ForgetRequest, kind: str, **kw: Any) -> vc.AnswerWindow | None:
        """Attach this request's one and only window of this kind."""
        if req.everything or getattr(req, kind) is not None:
            return None
        w = vc.AnswerWindow(req.id, self.session_id, kind, on_close=self._notify, **kw)
        setattr(req, kind, w)
        return w

    # ------------------------------------------------------- opening a card
    async def card_opened(self, request_id: str, *, spoken_turn: bool, speak: bool,
                          reference: tuple[float | None, float | None] | None,
                          mic_on: bool) -> str | None:
        """A turn on this connection opened a card. Returns the fixed text to
        speak in place of Claude's reply (None when the turn isn't spoken)."""
        req = self.forget.requests.get(request_id)
        if req is None or req.session_id != self.session_id or req.state != "open":
            return None
        voice_on = bool(self.memory.prefs.voice_confirm_deletions)
        typed = self._window(req, "typed", conversation_id=req.conversation_id)
        if typed is not None:
            typed.open(self.clock())
        if not speak:
            return None
        text = vc.prompt_text(self.forget.public(req), req.subject_named, voice_on)
        if voice_on and spoken_turn and mic_on:
            ref = vc.Reference(*reference) if reference else None
            self._window(req, "voice", reference=ref, conversation_id=req.conversation_id)
        return text

    def bind_prompt(self, request_id: str, speech_id: int) -> None:
        req = self.forget.requests.get(request_id)
        if req is not None and req.voice is not None and req.voice.state == "pending":
            req.voice.prompt_speech_id = speech_id

    async def playback_changed(self, speaker, client_playing: bool) -> None:
        """Open a voice window once its prompt has played to the end."""
        for req in self._mine():
            w = req.voice
            if w is None or w.state != "pending" or w.prompt_speech_id is None:
                continue
            if speaker.stopped_id == w.prompt_speech_id:
                w.close("prompt_interrupted")
                continue
            if speaker.finished_id < w.prompt_speech_id or speaker.active or client_playing:
                continue
            if not self.visible.get(req.id):
                w.close("card_hidden")
                await self.say(vc.HIDDEN_TEXT)
                continue
            w.open(self.clock(), self.audio_clock())
            await self.send({"type": "memory_forget_voice", "request_id": req.id, "state": "listening",
                             "hint": vc.LISTENING_HINT, "seconds": vc.WINDOW_S})
            loop = asyncio.get_running_loop()
            self._timers[id(w)] = loop.call_later(vc.WINDOW_S, self._timeout, w)

    def _timeout(self, w: vc.AnswerWindow) -> None:
        if w.state == "open":
            w.close("timeout")

    async def speech_interrupted(self) -> None:
        """JARVIS was stopped (barge-in, Stop, a new message): a prompt that
        didn't finish never opens its window."""
        for req in self._mine():
            if req.voice is not None and req.voice.state == "pending":
                req.voice.close("prompt_interrupted")

    async def visibility(self, request_id: str, visible: bool) -> None:
        self.visible[request_id] = visible
        req = self.forget.requests.get(request_id)
        if req is None or req.session_id != self.session_id:
            return
        if not visible and req.voice is not None and req.voice.state == "open":
            req.voice.close("card_hidden")
            await self.say(vc.HIDDEN_TEXT)

    def user_input(self, except_id: str | None = None) -> None:
        """Any other user input ends every open answer window on this connection."""
        for req in self._mine():
            for w in (req.voice, req.typed):
                if w is not None and w.state in ("pending", "open") and w.request_id != except_id:
                    w.close("other_input")

    # -------------------------------------------------------- spoken answers
    def claim(self, utterance: int, start_clock: int) -> bool:
        for req in self._mine():
            w = req.voice
            if w is not None and w.state == "open" and w.answer_utterance is None:
                w.answer_utterance = utterance
                w.state = "answering"          # this utterance is the only answer, whatever it says
                t = self._timers.pop(id(w), None)
                if t:
                    t.cancel()
                return True
        return False

    def _answering(self, utterance: int) -> tuple[ForgetRequest, vc.AnswerWindow] | None:
        for req in list(self.forget.requests.values()):
            w = req.voice
            if w is not None and w.answer_utterance == utterance and w.session_id == self.session_id:
                return req, w
        return None

    async def handle(self, utterance: int, audio: np.ndarray, facts: UtteranceFacts) -> Any:
        found = self._answering(utterance)
        if found is None:
            return AnswerHook.NOT_MINE
        req, w = found
        first = await asyncio.to_thread(self.stt.transcribe_detailed, audio, 0.0)
        kind = vc.classify(first.text)
        second = None
        if kind in ("approve", "cancel"):
            second = await asyncio.to_thread(self.stt.transcribe_detailed, audio, vc.SECOND_DECODE_TEMPERATURE)
        if w.state != "answering" or req.state != "open":
            # The card closed while this was being transcribed: discarded,
            # even if it was a clear "yes".
            await self._answer_event(req.id, "voice", "discarded", "")
            return None
        loud = features.loudness_db(audio, facts.probs)
        track = features.pitch_track(audio)
        pitch = features.pitch_hz(audio, track)
        ev = vc.Evidence(
            duration_s=facts.duration_s, speech_runs=facts.speech_runs,
            overlapped_playback=facts.overlapped_playback,
            started_s_after_prompt=(facts.start_clock - (w.opened_clock or 0)) / SAMPLE_RATE,
            prior_speech_frames=facts.prior_speech_frames, prior_coverage=facts.prior_coverage,
            loudness_db=loud, pitch_hz=pitch, pitch_frames=tuple(float(f) for f in track))
        verdict = vc.assess(vc.Decode(first.text, first.segments),
                            vc.Decode(second.text, second.segments) if second else None, ev, w.reference)
        log.info("voice answer: %s (%s)", verdict.action, verdict.reason)
        if verdict.action == "other":
            w.close("different_request")
            self.user_input()
            return first.text           # handled as a normal request; the card stays open
        if verdict.action == "cancel":
            ok = await self.forget.cancel(req.id, "by voice")
            await self._answer_event(req.id, "voice", "cancelled" if ok else "invalid", first.text)
            if ok:
                await self.say(vc.CANCELLED_TEXT)
            return None
        if verdict.action == "approve":
            try:
                result = await self.forget.confirm(req.id, via="voice", confidence=verdict.confidence,
                                                   session_id=self.session_id, window=w)
            except ForgetInvalid:
                w.close("invalid")
                await self._answer_event(req.id, "voice", "invalid", first.text)
                return None
            if result["status"] == "deleted":
                await self._answer_event(req.id, "voice", "deleted", first.text, result)
                await self.say(vc.done_text(result["count"]))
            else:
                w.close("changed")
                if req.typed is not None:
                    req.typed.close("voice_answered")
                await self._answer_event(req.id, "voice", "changed", first.text)
                await self.say(vc.CHANGED_TEXT)
            return None
        w.close(verdict.reason)
        if req.typed is not None:
            req.typed.close("voice_answered")
        await self._answer_event(req.id, "voice", "button_required", first.text, reason=verdict.reason)
        await self.say(vc.UNCERTAIN_TEXT)
        return None

    # -------------------------------------------------------- typed answers
    async def typed(self, text: str, conversation_id: str | None) -> bool:
        """A typed chat message. Returns True if it was consumed as a card answer."""
        target = None
        for req in self._mine():
            w = req.typed
            if (w is not None and w.state == "open" and w.conversation_id == conversation_id
                    and self.visible.get(req.id) and w.opened_at is not None
                    and self.clock() - w.opened_at <= vc.WINDOW_S):
                target = (req, w)
                break
        kind = vc.classify(text) if target else "other"
        if target is None or kind == "other":
            self.user_input()
            return False
        req, w = target
        w.state = "answering"
        self.user_input(except_id=req.id)
        if req.voice is not None and req.voice.state in ("pending", "open"):
            req.voice.close("typed_answered")
        if kind == "cancel":
            ok = await self.forget.cancel(req.id, "by typing")
            await self._answer_event(req.id, "typed", "cancelled" if ok else "invalid", text,
                                     message=vc.CANCELLED_TEXT if ok else None)
            return True
        if kind == "approve":
            try:
                result = await self.forget.confirm(req.id, via="typed", session_id=self.session_id, window=w)
            except ForgetInvalid as exc:
                w.close("invalid")
                await self._answer_event(req.id, "typed", "invalid", text, message=str(exc))
                return True
            if result["status"] == "deleted":
                await self._answer_event(req.id, "typed", "deleted", text, result,
                                         message=vc.done_text(result["count"]))
            else:
                w.close("changed")
                await self._answer_event(req.id, "typed", "changed", text, message=vc.CHANGED_TEXT)
            return True
        w.close("ambiguous")
        await self._answer_event(req.id, "typed", "button_required", text,
                                 message="I couldn't confirm that. " + vc.BUTTON_TEXT)
        return True

    async def _answer_event(self, request_id: str, via: str, result: str, heard: str,
                            outcome: dict[str, Any] | None = None, reason: str | None = None,
                            message: str | None = None) -> None:
        msg: dict[str, Any] = {"type": "memory_forget_answer", "request_id": request_id, "via": via,
                               "result": result, "heard": heard[:100]}
        if reason:
            msg["reason"] = reason
        if message:
            msg["message"] = message
        if outcome and outcome.get("undo_id"):
            msg["undo_id"] = outcome["undo_id"]
            msg["count"] = outcome["count"]
        await self._safe_send(msg)

    def close(self) -> None:
        for t in self._timers.values():
            t.cancel()
        self._timers.clear()
