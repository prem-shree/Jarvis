"""Per-connection voice pipelines.

``Listener``: microphone PCM in -> VAD -> utterances -> Whisper -> transcripts.
``Speaker``:  streamed reply text -> sentences -> Piper -> PCM frames out.

Neither class knows about WebSockets; they talk through the ``send_json`` /
``send_bytes`` callables they are given.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import struct
import time
import wave
from collections.abc import Awaitable, Callable
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from jarvis.voice import features
from jarvis.voice.engines import VoiceEngines
from jarvis.voice.stt import STTUnavailable
from jarvis.voice.text import SentenceChunker
from jarvis.voice.tts import TTSUnavailable
from jarvis.voice.vad import FRAME, SAMPLE_RATE, Segmenter, SegmenterConfig
from jarvis.voice.wakeword import WakeWordUnavailable, model_keywords, sensitivity_to_threshold

log = logging.getLogger("jarvis.voice")

SendJson = Callable[[dict[str, Any]], Awaitable[None]]
SendBytes = Callable[[bytes], Awaitable[None]]

MAX_AUDIO_MESSAGE = 64 * 1024     # bytes per binary frame from the client (~2 s)
INTERIM_EVERY_S = 1.0             # live-transcription refresh while speaking
TTS_CHUNK_BYTES = 22050           # ~0.5 s of 22.05 kHz 16-bit audio per frame


def save_wav(path: Path, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)


WAKE_REPLAY_S = 2.0             # audio before the detection replayed on wake (covers the phrase)
WAKE_LISTEN_S = 8.0             # after "Hey JARVIS": how long to wait for the request
WAKE_REFRACTORY_S = 2.0         # ignore further detections right after one
PLAYBACK_GUARD_TAIL_S = 1.0     # JARVIS's voice still echoing after playback ends
CHAT_GRACE_S = 3.0              # time for a final transcript to become a chat turn


_LEADING_FILLER = {"hey", "hi", "hay", "hello", "ok", "okay", "a", "oh", "yo"}


def _similar(word: str, key: str) -> bool:
    """Equal, or one edit apart for longer words (Whisper's "Jervis", "Jarvi")."""
    if word == key:
        return True
    if len(key) < 5 or abs(len(word) - len(key)) > 1:
        return False
    prev = list(range(len(key) + 1))
    for i, cw in enumerate(word, 1):
        cur = [i]
        for j, ck in enumerate(key, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (cw != ck)))
        prev = cur
    return prev[-1] <= 1


def strip_wake_phrase(text: str, keywords: list[str], search_words: int = 1) -> str:
    """Remove the wake phrase ("Hey JARVIS,") from a transcribed request.

    search_words > 1 also drops words heard just before the phrase (audio
    replayed from before the detection can include the tail of other talk).
    """
    text = text.strip()
    if not keywords:
        return text
    tokens = list(re.finditer(r"[A-Za-z0-9']+", text))
    k = len(keywords)
    for i in range(min(len(tokens) - k + 1, search_words + 1)):
        if i >= search_words and tokens[i - 1].group().lower() not in _LEADING_FILLER:
            break                    # only "hey"/"ok" may precede the phrase at the start
        if not all(_similar(tokens[i + j].group().lower(), keywords[j]) for j in range(k - 1)):
            continue
        last = i + k - 1
        end = None
        if _similar(tokens[last].group().lower(), keywords[-1]):
            end = tokens[last].end()
        elif last + 1 < len(tokens) and _similar(
                tokens[last].group().lower() + tokens[last + 1].group().lower(), keywords[-1]):
            end = tokens[last + 1].end()       # split by the recogniser: "JAR is"
        if end is not None:
            rest = re.sub(r"^[\s,.!?;:\-\u2013\u2014]+", "", text[end:]).strip()
            return rest[:1].upper() + rest[1:]
    return text


class WakeStats:
    """Counters for validating the wake word on real hardware (the test panel).

    Only numbers: no audio and no text. Reset each time the mic is switched on.
    """

    def __init__(self) -> None:
        self.armed_samples = 0         # audio checked while waiting for the wake word
        self.detections = 0            # detector fired (voice), before confirmation
        self.confirmed = 0
        self.rejected = 0              # near-misses stopped by speech recognition
        self.manual = 0                # "Talk now" / hotkey
        self.during_playback = 0       # detections while JARVIS was talking
        self.suppressed_self = 0       # high scores ignored because JARVIS said the phrase
        self.max_idle = 0.0            # highest score that did not wake, JARVIS silent
        self.max_playback = 0.0        # highest score that did not wake, JARVIS talking

    def as_dict(self) -> dict[str, Any]:
        return {"listened_s": round(self.armed_samples / SAMPLE_RATE, 1), "detections": self.detections,
                "confirmed": self.confirmed, "rejected": self.rejected, "manual": self.manual,
                "during_playback": self.during_playback, "suppressed_self": self.suppressed_self,
                "max_idle": round(self.max_idle, 3), "max_playback": round(self.max_playback, 3)}


MONITOR_EVERY = 4                # detector steps (80 ms each) per wake_level message


def contains_wake_phrase(text: str, keywords: list[str]) -> bool:
    return bool(keywords) and strip_wake_phrase(text, keywords, search_words=12) != text.strip()


FRAME_LOG_S = 40.0                # per-frame VAD history kept for answer checks
QUIET_BEFORE_S = 2.0


@dataclass
class UtteranceFacts:
    """What the pipeline saw of one utterance (for spoken-confirmation checks)."""
    start_clock: int                 # audio clock (samples) of the first utterance frame
    duration_s: float
    speech_runs: int
    overlapped_playback: bool        # any frame during JARVIS's audio or its echo tail
    prior_speech_frames: int         # speech-like frames in the 2 s before, while JARVIS was silent
    prior_coverage: float            # share of those non-playback frames the VAD assessed
    probs: list[float]


class AnswerHook:
    """Interface the session gives the Listener to route a card answer.

    handle() returns NOT_MINE (not an answer: the normal path runs), None
    (consumed as an answer) or text (the answer window closed because this
    was a different request: deliver this transcript as usual).
    """

    NOT_MINE: Any = object()

    def claim(self, utterance: int, start_clock: int) -> bool:  # pragma: no cover - interface
        return False

    async def handle(self, utterance: int, audio: np.ndarray, facts: UtteranceFacts) -> str | None:  # pragma: no cover
        return AnswerHook.NOT_MINE


class Listener:
    """Microphone audio of one connection -> transcripts.

    Modes (from preferences, fixed when the mic is switched on):
      manual  Phase 2 behaviour: every utterance is transcribed.
      wake    "armed": only the wake-word detector runs (no VAD, no Whisper);
              audio is scored and dropped. On "Hey JARVIS" -> "awake": the
              request is segmented and transcribed as in manual mode, the
              conversation continues for a follow-up window after each
              reply, then it re-arms.
    Timing uses audio time (samples received), so it is exact and testable.
    """

    def __init__(self, engines: VoiceEngines, send: SendJson,
                 on_speech_start: Callable[[], Awaitable[None]],
                 recordings_dir: Path,
                 on_wake: Callable[[float, asyncio.Task | None], Awaitable[None]] | None = None):
        self.engines = engines
        self.send = send
        self.on_speech_start = on_speech_start
        self.on_wake = on_wake
        self.recordings_dir = recordings_dir
        self.active = False
        self.mode = "manual"
        self.phase = "off"           # off | listening (manual) | armed | awake (wake)
        self.segmenter = Segmenter(SegmenterConfig())
        self._vad = None
        self._detector = None
        self._keywords: list[str] = []
        self._rest = np.zeros(0, dtype=np.float32)
        self._utterance = 0
        self._last_interim = 0.0
        self._interim_task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        # Set by the session before every feed().
        self.busy = False            # JARVIS is answering or speaking
        self.playing = False         # JARVIS's voice is being played
        self.self_wake_risk = False  # what JARVIS is saying contains the wake word
        # Wake-mode state, in samples of audio time.
        self._clock = 0
        self._awake_until = 0
        self._refractory_until = 0
        self._last_playing = -10 ** 9
        self._history: list[np.ndarray] = []
        self._history_len = 0
        self._pending_finals = 0
        self._last_risky = -10 ** 9
        self._wake_utterance = 0     # first utterance after a wake: contains the phrase
        self._verify_task: asyncio.Task | None = None
        self._discard_through = 0    # utterances belonging to a rejected wake
        self.last_score = 0.0
        self.stats = WakeStats()
        self.monitor = False         # the wake-word test panel is open
        self._monitor_peak = 0.0
        self._monitor_steps = 0
        self.last_speech_end: float | None = None   # monotonic time, for latency figures
        # Audio clock for every mode, and a short per-frame history:
        # (clock at frame end, VAD probability or None if not assessed, JARVIS audible).
        self.audio_clock = 0
        self._last_play_clock = -10 ** 9
        self._frames: deque[tuple[int, float | None, bool]] = deque(maxlen=int(FRAME_LOG_S * SAMPLE_RATE / FRAME))
        self._facts: dict[int, UtteranceFacts] = {}
        self.answer_hook: AnswerHook | None = None
        self.last_reference: tuple[float | None, float | None] | None = None   # loudness, pitch

    @property
    def strict(self) -> bool:
        return self.segmenter.strict

    @strict.setter
    def strict(self, value: bool) -> None:
        self.segmenter.strict = value

    def _state(self, loading: bool = False, reason: str | None = None) -> dict[str, Any]:
        msg = {"type": "voice_state", "listening": self.active, "loading": loading,
               "mode": self.mode, "phase": self.phase}
        if self.mode == "wake":
            msg["wake_model"] = self.engines.prefs.wake_model
        if reason:
            msg["reason"] = reason
        return msg

    async def start(self, sample_rate: int) -> bool:
        if sample_rate != SAMPLE_RATE:
            await self.send({"type": "voice_error", "component": "mic",
                             "message": f"Unsupported sample rate {sample_rate}; expected {SAMPLE_RATE}."})
            return False
        prefs = self.engines.prefs
        self.mode = "wake" if prefs.activation == "wake_word" else "manual"
        await self.send({**self._state(loading=True), "listening": False})
        try:
            if self._vad is None:
                self._vad = await asyncio.to_thread(self.engines.vad_factory)
            await asyncio.to_thread(self.engines.stt.load)
            if self.mode == "wake":
                self._detector = await asyncio.to_thread(self.engines.wake.detector, prefs.wake_model)
                self._keywords = model_keywords(prefs.wake_model)
        except STTUnavailable as exc:
            await self._fail("stt", str(exc))
            return False
        except WakeWordUnavailable as exc:
            await self._fail("wake", f"{exc} Or switch Activation to 'Mic button' in Voice settings.")
            return False
        except Exception as exc:  # VAD model / onnxruntime problems
            log.exception("voice start failed")
            await self._fail("vad", f"Voice activity detector unavailable: {exc}")
            return False
        self._vad.reset()
        self.segmenter.reset()
        self.segmenter.cfg.end_silence_ms = prefs.end_silence_ms
        self._rest = np.zeros(0, dtype=np.float32)
        self._clock = 0
        self._refractory_until = 0
        self._last_playing = self._last_risky = -10 ** 9
        self._history, self._history_len = [], 0
        self.stats = WakeStats()
        self.phase = "armed" if self.mode == "wake" else "listening"
        self.active = True
        await self.send(self._state())
        return True

    async def _fail(self, component: str, message: str) -> None:
        self.active = False
        self.phase = "off"
        await self.send({"type": "voice_error", "component": component, "message": message})
        await self.send(self._state())

    async def stop(self) -> None:
        was = self.active
        self.active = False
        self.phase = "off"
        self.segmenter.reset()
        self._rest = np.zeros(0, dtype=np.float32)
        # Mic off means off: speech still being transcribed is dropped rather
        # than turning into a request after the user switched the mic off.
        for t in list(self._tasks):
            t.cancel()
        if self._interim_task:
            self._interim_task.cancel()
        if was:
            await self.send(self._state())

    async def close(self) -> None:
        self.active = False
        self.phase = "off"
        for t in list(self._tasks):
            t.cancel()
        if self._interim_task:
            self._interim_task.cancel()

    async def wake_now(self, source: str = "manual") -> bool:
        """Wake without the phrase (the "talk now" button)."""
        if not self.active or self.mode != "wake":
            return False
        self.stats.manual += 1
        await self._wake(1.0, source=source, replay=False)
        return True

    async def _verify(self, audio: np.ndarray) -> bool:
        """Second opinion from Whisper on the audio around the detection.

        The detector alone also fires on near-misses ("Hey Travis", "a jar
        of this"). Whisper runs only here, once per detection, so the
        always-on cost stays with the small detector.
        """
        try:
            text = await asyncio.to_thread(self.engines.stt.transcribe, audio, True)
        except Exception:
            log.exception("wake verification failed")
            text = ""
        confirmed = contains_wake_phrase(text, self._keywords)
        if confirmed:
            self.stats.confirmed += 1
        else:
            self.stats.rejected += 1
        if self.monitor:
            # Shown only in the open test panel, never logged or stored.
            await self.send({"type": "wake_check", "confirmed": confirmed, "heard": text.strip()[:200]})
        if confirmed:
            return True
        if self.active and self.phase == "awake":
            # Drop the utterance in progress and anything already queued:
            # it was never addressed to JARVIS.
            self._discard_through = self._utterance
            if self._interim_task:
                self._interim_task.cancel()
            self.segmenter.reset()
            self._rest = np.zeros(0, dtype=np.float32)
            self.phase = "armed"
            await self.send({"type": "wake_rejected"})
            await self.send(self._state(reason="not_confirmed"))
        return False

    # ---- audio in -------------------------------------------------------

    async def feed(self, data: bytes) -> None:
        if not self.active or not data:
            return
        if len(data) > MAX_AUDIO_MESSAGE or len(data) % 2:
            return  # malformed or oversized frame: ignore
        pcm = np.frombuffer(data, dtype="<i2")
        samples = pcm.astype(np.float32) / 32768.0
        self.audio_clock += len(pcm)
        if self.playing:
            self._last_play_clock = self.audio_clock
        if self.mode == "manual":
            await self._segment(samples)
            return
        self._clock += len(pcm)
        if self.playing:
            self._last_playing = self._clock
            if self.self_wake_risk:
                self._last_risky = self._clock
        self._remember(samples)
        if self.phase == "armed":
            self.stats.armed_samples += len(pcm)
        scores = self._detector.process(pcm)
        if scores:
            self.last_score = max(scores)
            self._monitor_peak = max(self._monitor_peak, self.last_score)
            if self.monitor:
                await self._report_level(len(scores))
        for score in scores:
            if self._should_wake(score):
                if self.playing:
                    self.stats.during_playback += 1
                await self._wake(score)
                return          # the replay already covered this frame
        if scores:
            self._track(scores)  # scores that did not wake: the margin against false wakes
        if self.phase == "awake":
            await self._segment(samples)
            if self.active:
                await self._maybe_rearm()

    def _track(self, scores: list[float]) -> None:
        peak = max(scores)
        if self.phase != "armed":
            return
        talking = self.playing or self._clock - self._last_playing < PLAYBACK_GUARD_TAIL_S * SAMPLE_RATE
        if talking:
            self.stats.max_playback = max(self.stats.max_playback, peak)
        else:
            self.stats.max_idle = max(self.stats.max_idle, peak)

    def effective_threshold(self) -> float:
        """The score needed to wake right now (raised while JARVIS talks)."""
        threshold = sensitivity_to_threshold(self.engines.prefs.wake_sensitivity)
        tail = PLAYBACK_GUARD_TAIL_S * SAMPLE_RATE
        if self.playing or self._clock - self._last_playing < tail:
            threshold += (1.0 - threshold) * 0.5   # echo of JARVIS's voice: be stricter
        return threshold

    async def _report_level(self, steps: int) -> None:
        self._monitor_steps += steps
        if self._monitor_steps < MONITOR_EVERY:
            return
        self._monitor_steps = 0
        peak, self._monitor_peak = self._monitor_peak, 0.0
        await self.send({"type": "wake_level", "score": round(peak, 3),
                         "threshold": round(self.effective_threshold(), 3), "phase": self.phase,
                         "playing": self.playing, "stats": self.stats.as_dict()})

    def _remember(self, samples: np.ndarray) -> None:
        self._history.append(samples)
        self._history_len += len(samples)
        keep = int(WAKE_REPLAY_S * SAMPLE_RATE)
        while self._history and self._history_len - len(self._history[0]) >= keep:
            self._history_len -= len(self._history.pop(0))

    def _should_wake(self, score: float) -> bool:
        if self._clock < self._refractory_until:
            return False
        if self.phase == "awake" and not self.busy:
            return False                 # already listening to the user
        threshold = self.effective_threshold()
        tail = PLAYBACK_GUARD_TAIL_S * SAMPLE_RATE
        if self._clock - self._last_risky < tail or (self.playing and self.self_wake_risk):
            if score >= threshold:
                self.stats.suppressed_self += 1
            return False                 # JARVIS itself is saying the wake word
        return score >= threshold

    async def _wake(self, score: float, source: str = "voice", replay: bool = True) -> None:
        self._refractory_until = self._clock + int(WAKE_REFRACTORY_S * SAMPLE_RATE)
        self._detector.reset()
        self.phase = "awake"
        self._awake_until = self._clock + int(WAKE_LISTEN_S * SAMPLE_RATE)
        self.segmenter.reset()
        self.segmenter.strict = False
        self._vad.reset()
        self._rest = np.zeros(0, dtype=np.float32)
        self._wake_utterance = self._utterance + 1
        self._verify_task = None
        if source == "voice":
            self.stats.detections += 1
            replayed = np.concatenate(self._history) if self._history else np.zeros(0, np.float32)
            self._verify_task = self._spawn(self._verify(replayed))
        await self.send({"type": "wake", "model": self.engines.prefs.wake_model,
                         "score": round(score, 3), "source": source})
        await self.send(self._state())
        if self.on_wake:
            await self.on_wake(score, self._verify_task)
        if replay and self._history:
            # The request often follows the phrase without a pause: start the
            # VAD from just before the detection so its first word isn't lost.
            audio = np.concatenate(self._history)
            await self._segment(audio)

    async def _maybe_rearm(self) -> None:
        followup = int(self.engines.prefs.followup_s * SAMPLE_RATE)
        if self.busy:
            # The request became a turn: from here on only the follow-up
            # window (counted from the end of JARVIS's reply) matters.
            self._awake_until = self._clock + followup
            return
        if self.segmenter.in_speech or self._pending_finals:
            return
        if self._clock >= self._awake_until:
            self.phase = "armed"
            self.segmenter.reset()
            await self.send(self._state(reason="timeout"))

    # ---- segmentation + transcription ----------------------------------

    async def _segment(self, samples: np.ndarray) -> None:
        if self.busy and not self.engines.prefs.interrupt_on_speech:
            # Speech can't interrupt JARVIS: ignore it rather than queue it up.
            if self.segmenter.in_speech:
                self.segmenter.reset()
            for i in range(0, len(samples) // FRAME):
                self._log_frame(self.audio_clock - len(samples) + (i + 1) * FRAME, None)
            self._rest = np.zeros(0, dtype=np.float32)
            return
        buf = np.concatenate([self._rest, samples]) if len(self._rest) else samples
        n = (len(buf) // FRAME) * FRAME
        self._rest = buf[n:].copy()
        for i in range(0, n, FRAME):
            frame = buf[i:i + FRAME]
            prob = self._vad.prob(frame)
            self._log_frame(self.audio_clock - (len(buf) - (i + FRAME)), prob)
            event = self.segmenter.push(frame, prob)
            if event is None:
                if self.segmenter.in_speech:
                    self._maybe_interim()
                continue
            if event.kind == "start":
                self._utterance += 1
                self._last_interim = time.monotonic()
                if self.answer_hook is not None:
                    n_utt = len(self.segmenter.utterance_audio()) // FRAME
                    start = self._frames[-1][0] - n_utt * FRAME if self._frames else self.audio_clock
                    self.answer_hook.claim(self._utterance, start)
                await self.send({"type": "vad", "event": "speech_start", "utterance": self._utterance})
                await self.on_speech_start()
            elif event.kind == "end":
                if self._interim_task:
                    self._interim_task.cancel()
                self.last_speech_end = time.monotonic()
                await self.send({"type": "vad", "event": "speech_end", "utterance": self._utterance,
                                 "reason": event.reason})
                self._pending_finals += 1
                self._facts[self._utterance] = self._utterance_facts(event)
                self._spawn(self._final(self._utterance, event.audio))
            if not self.active:
                return

    def _log_frame(self, clock: int, prob: float | None) -> None:
        audible = self.playing or clock - self._last_play_clock < PLAYBACK_GUARD_TAIL_S * SAMPLE_RATE
        self._frames.append((clock, prob, audible))

    def _utterance_facts(self, event) -> UtteranceFacts:
        n = len(event.audio) // FRAME
        frames = list(self._frames)
        end = len(frames) - event.tail_dropped
        utt = frames[max(0, end - n):end]
        start_clock = (utt[0][0] - FRAME) if utt else self.audio_clock
        before = [f for f in frames[:max(0, end - n)]
                  if start_clock - QUIET_BEFORE_S * SAMPLE_RATE <= f[0] - FRAME < start_clock]
        expected = int(QUIET_BEFORE_S * SAMPLE_RATE / FRAME)
        audible = sum(1 for f in before if f[2])
        quiet_needed = max(0, expected - audible)
        assessed = sum(1 for f in before if not f[2] and f[1] is not None)
        probs = [f[1] if f[1] is not None else 0.0 for f in utt]
        return UtteranceFacts(
            start_clock=start_clock,
            duration_s=len(event.audio) / SAMPLE_RATE,
            speech_runs=features.speech_runs(probs),
            overlapped_playback=any(f[2] for f in utt),
            prior_speech_frames=sum(1 for f in before if not f[2] and (f[1] or 0.0) >= 0.5),
            prior_coverage=1.0 if quiet_needed == 0 else min(1.0, assessed / quiet_needed),
            probs=probs)

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _maybe_interim(self) -> None:
        now = time.monotonic()
        if now - self._last_interim < INTERIM_EVERY_S:
            return
        if self._interim_task and not self._interim_task.done():
            return
        self._last_interim = now
        self._interim_task = self._spawn(self._interim(self._utterance, self.segmenter.utterance_audio()))

    def _clean(self, utt: int, text: str) -> str:
        # In wake mode the request may start with the phrase ("Hey JARVIS,
        # what's ..."): the phrase is how the user addressed JARVIS, not part
        # of what they asked.
        if self.mode == "wake":
            # The utterance right after a detection includes the replayed
            # phrase (and possibly a few words before it); later ones only
            # if the user repeats the phrase at the start.
            return strip_wake_phrase(text, self._keywords, 8 if utt == self._wake_utterance else 1)
        return text

    async def _interim(self, utt: int, audio: np.ndarray) -> None:
        if utt == self._wake_utterance and self._verify_task is not None and not self._verify_task.done():
            return          # nothing of a not-yet-confirmed wake is shown or sent
        try:
            text = await asyncio.to_thread(self.engines.stt.transcribe, audio, False)
        except Exception:
            return
        text = self._clean(utt, text)
        if text and self.segmenter.in_speech and utt == self._utterance and utt > self._discard_through:
            await self.send({"type": "transcript", "utterance": utt, "text": text, "final": False})

    async def _final(self, utt: int, audio: np.ndarray) -> None:
        facts = self._facts.pop(utt, None)
        try:
            known: str | None = None
            hook = self.answer_hook
            if hook is not None and facts is not None and utt > self._discard_through:
                try:
                    passed = await hook.handle(utt, audio, facts)
                except Exception:
                    log.exception("answer handling failed")
                    passed = AnswerHook.NOT_MINE
                if passed is None:
                    # Consumed as an answer to a confirmation card: never a chat turn.
                    await self.send({"type": "transcript", "utterance": utt, "text": "", "final": True,
                                     "answer": True})
                    return
                if passed is not AnswerHook.NOT_MINE:
                    known = passed
            t0 = time.monotonic()
            if known is not None:
                text = known
            else:
                try:
                    text = await asyncio.to_thread(self.engines.stt.transcribe, audio, True)
                except Exception as exc:
                    log.exception("transcription failed")
                    await self.send({"type": "voice_error", "component": "stt",
                                     "message": f"Transcription failed: {exc}"})
                    text = ""
            stt_ms = round((time.monotonic() - t0) * 1000)
            if utt == self._wake_utterance and self._verify_task is not None:
                # Don't let a request out before the wake itself is confirmed.
                with contextlib.suppress(Exception):
                    await asyncio.shield(self._verify_task)
            if utt <= self._discard_through:
                await self.send({"type": "transcript", "utterance": utt, "text": "", "final": True,
                                 "discarded": True})
                return
            raw = text
            text = self._clean(utt, text)
            if text and self.engines.prefs.retain_audio:
                name = datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{utt}.wav"
                with contextlib.suppress(OSError):
                    await asyncio.to_thread(save_wav, self.recordings_dir / name, audio)
            if self.mode == "wake" and self.phase == "awake":
                if text:
                    # Give the transcript time to arrive back as a chat turn.
                    self._awake_until = max(self._awake_until, self._clock + int(CHAT_GRACE_S * SAMPLE_RATE))
                elif raw:
                    # Only the wake phrase was heard ("Hey JARVIS" ... pause):
                    # keep listening for the request.
                    self._awake_until = self._clock + int(WAKE_LISTEN_S * SAMPLE_RATE)
                    self._wake_utterance = self._utterance + 1
            if text and facts is not None:
                # Loudness and pitch of the request, for the coarse consistency
                # check on a later spoken answer (not speaker identification).
                with contextlib.suppress(Exception):
                    self.last_reference = await asyncio.to_thread(
                        lambda: (features.loudness_db(audio, facts.probs), features.pitch_hz(audio)))
            await self.send({"type": "transcript", "utterance": utt, "text": text, "final": True,
                             "stt_ms": stt_ms,
                             "audio_ms": round(len(audio) / SAMPLE_RATE * 1000)})
        finally:
            self._pending_finals = max(0, self._pending_finals - 1)


def _wake_pattern(model_id: str) -> re.Pattern | None:
    words = model_keywords(model_id) if model_id else []
    if not words:
        return None
    return re.compile(r"\b" + r"\W+".join(re.escape(w) for w in words) + r"\b", re.IGNORECASE)


class Speaker:
    """Speaks one reply at a time; synthesis runs ahead of playback."""

    def __init__(self, engines: VoiceEngines, send_json: SendJson, send_bytes: SendBytes):
        self.engines = engines
        self.send_json = send_json
        self.send_bytes = send_bytes
        self._speech_id = 0
        self._queue: asyncio.Queue[str | None] | None = None
        self._chunker: SentenceChunker | None = None
        self._worker: asyncio.Task | None = None
        self.fed_any = False
        self._wake_re: re.Pattern | None = None
        self.mentions_wake = False   # this reply says the wake word (self-trigger guard)
        self.finished_id = 0         # last speech that played to its end (all audio sent)
        self.stopped_id = 0          # last speech that was stopped part-way

    @property
    def active(self) -> bool:
        return self._worker is not None and not self._worker.done()

    async def begin(self) -> int:
        await self.stop(notify=False)
        self._speech_id += 1
        self._queue = asyncio.Queue()
        self._chunker = SentenceChunker(early_first=True)
        self.fed_any = False
        self.mentions_wake = False
        self._wake_re = _wake_pattern(self.engines.prefs.wake_model)
        self._worker = asyncio.create_task(self._run(self._speech_id, self._queue))
        return self._speech_id

    def feed(self, text: str) -> None:
        if self._queue is None or self._chunker is None:
            return
        self.fed_any = True
        for sentence in self._chunker.feed(text):
            self._enqueue(sentence)

    def finish(self) -> None:
        if self._queue is None or self._chunker is None:
            return
        for sentence in self._chunker.flush():
            self._enqueue(sentence)
        self._queue.put_nowait(None)
        self._queue = None
        self._chunker = None

    def _enqueue(self, sentence: str) -> None:
        # "J.A.R.V.I.S." is still the wake word when spoken.
        if self._wake_re is not None and self._wake_re.search(re.sub(r"(?<=\w)\.(?=\w)", "", sentence)):
            self.mentions_wake = True
        self._queue.put_nowait(sentence)

    async def say(self, text: str) -> int:
        speech_id = await self.begin()
        self.feed(text)
        self.finish()
        return speech_id

    async def stop(self, notify: bool = True) -> bool:
        worker, self._worker = self._worker, None
        self._queue = None
        self._chunker = None
        running = worker is not None and not worker.done()
        if running:
            self.stopped_id = self._speech_id
        if worker is not None:
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await worker
        if notify:
            await self.send_json({"type": "tts_stop", "speech_id": self._speech_id})
        return running

    async def _run(self, speech_id: int, queue: asyncio.Queue) -> None:
        started = False
        try:
            voice = await asyncio.to_thread(self.engines.active_voice)
            rate = await asyncio.to_thread(self.engines.tts.sample_rate, voice)
            speed = self.engines.prefs.speed
            header = struct.pack("<I", speech_id)
            while True:
                sentence = await queue.get()
                if sentence is None:
                    break
                chunks = await asyncio.to_thread(
                    lambda s=sentence: list(self.engines.tts.synthesize(s, voice, speed)))
                if not started:
                    await self.send_json({"type": "tts_start", "speech_id": speech_id,
                                          "sample_rate": rate, "voice": voice})
                    started = True
                for pcm in chunks:
                    for i in range(0, len(pcm), TTS_CHUNK_BYTES):
                        await self.send_bytes(header + pcm[i:i + TTS_CHUNK_BYTES])
            self.finished_id = speech_id     # before tts_end, which the client answers
            if started:
                await self.send_json({"type": "tts_end", "speech_id": speech_id})
        except TTSUnavailable as exc:
            await self.send_json({"type": "voice_error", "component": "tts", "message": str(exc)})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("speech synthesis failed")
            await self.send_json({"type": "voice_error", "component": "tts",
                                  "message": f"Speech synthesis failed: {exc}"})
