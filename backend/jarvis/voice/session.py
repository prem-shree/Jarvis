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
import struct
import time
import wave
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from jarvis.voice.engines import VoiceEngines
from jarvis.voice.stt import STTUnavailable
from jarvis.voice.text import SentenceChunker
from jarvis.voice.tts import TTSUnavailable
from jarvis.voice.vad import FRAME, SAMPLE_RATE, Segmenter, SegmenterConfig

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


class Listener:
    def __init__(self, engines: VoiceEngines, send: SendJson,
                 on_speech_start: Callable[[], Awaitable[None]],
                 recordings_dir: Path):
        self.engines = engines
        self.send = send
        self.on_speech_start = on_speech_start
        self.recordings_dir = recordings_dir
        self.active = False
        self.segmenter = Segmenter(SegmenterConfig())
        self._vad = None
        self._rest = np.zeros(0, dtype=np.float32)
        self._utterance = 0
        self._last_interim = 0.0
        self._interim_task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    @property
    def strict(self) -> bool:
        return self.segmenter.strict

    @strict.setter
    def strict(self, value: bool) -> None:
        self.segmenter.strict = value

    async def start(self, sample_rate: int) -> bool:
        if sample_rate != SAMPLE_RATE:
            await self.send({"type": "voice_error", "component": "mic",
                             "message": f"Unsupported sample rate {sample_rate}; expected {SAMPLE_RATE}."})
            return False
        await self.send({"type": "voice_state", "listening": False, "loading": True})
        try:
            if self._vad is None:
                self._vad = await asyncio.to_thread(self.engines.vad_factory)
            await asyncio.to_thread(self.engines.stt.load)
        except STTUnavailable as exc:
            await self._fail("stt", str(exc))
            return False
        except Exception as exc:  # VAD model / onnxruntime problems
            log.exception("voice start failed")
            await self._fail("vad", f"Voice activity detector unavailable: {exc}")
            return False
        self._vad.reset()
        self.segmenter.reset()
        self.segmenter.cfg.end_silence_ms = self.engines.prefs.end_silence_ms
        self._rest = np.zeros(0, dtype=np.float32)
        self.active = True
        await self.send({"type": "voice_state", "listening": True, "loading": False})
        return True

    async def _fail(self, component: str, message: str) -> None:
        self.active = False
        await self.send({"type": "voice_error", "component": component, "message": message})
        await self.send({"type": "voice_state", "listening": False, "loading": False})

    async def stop(self) -> None:
        was = self.active
        self.active = False
        self.segmenter.reset()
        self._rest = np.zeros(0, dtype=np.float32)
        if self._interim_task:
            self._interim_task.cancel()
        if was:
            await self.send({"type": "voice_state", "listening": False, "loading": False})

    async def close(self) -> None:
        self.active = False
        for t in list(self._tasks):
            t.cancel()
        if self._interim_task:
            self._interim_task.cancel()

    async def feed(self, data: bytes) -> None:
        if not self.active or not data:
            return
        if len(data) > MAX_AUDIO_MESSAGE or len(data) % 2:
            return  # malformed or oversized frame: ignore
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
        buf = np.concatenate([self._rest, samples]) if len(self._rest) else samples
        n = (len(buf) // FRAME) * FRAME
        self._rest = buf[n:].copy()
        for i in range(0, n, FRAME):
            frame = buf[i:i + FRAME]
            event = self.segmenter.push(frame, self._vad.prob(frame))
            if event is None:
                if self.segmenter.in_speech:
                    self._maybe_interim()
                continue
            if event.kind == "start":
                self._utterance += 1
                self._last_interim = time.monotonic()
                await self.send({"type": "vad", "event": "speech_start", "utterance": self._utterance})
                await self.on_speech_start()
            elif event.kind == "end":
                if self._interim_task:
                    self._interim_task.cancel()
                await self.send({"type": "vad", "event": "speech_end", "utterance": self._utterance,
                                 "reason": event.reason})
                self._spawn(self._final(self._utterance, event.audio))
            if not self.active:
                return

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

    async def _interim(self, utt: int, audio: np.ndarray) -> None:
        try:
            text = await asyncio.to_thread(self.engines.stt.transcribe, audio, False)
        except Exception:
            return
        if text and self.segmenter.in_speech and utt == self._utterance:
            await self.send({"type": "transcript", "utterance": utt, "text": text, "final": False})

    async def _final(self, utt: int, audio: np.ndarray) -> None:
        try:
            text = await asyncio.to_thread(self.engines.stt.transcribe, audio, True)
        except Exception as exc:
            log.exception("transcription failed")
            await self.send({"type": "voice_error", "component": "stt", "message": f"Transcription failed: {exc}"})
            text = ""
        if text and self.engines.prefs.retain_audio:
            name = datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{utt}.wav"
            with contextlib.suppress(OSError):
                await asyncio.to_thread(save_wav, self.recordings_dir / name, audio)
        await self.send({"type": "transcript", "utterance": utt, "text": text, "final": True})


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

    @property
    def active(self) -> bool:
        return self._worker is not None and not self._worker.done()

    async def begin(self) -> int:
        await self.stop(notify=False)
        self._speech_id += 1
        self._queue = asyncio.Queue()
        self._chunker = SentenceChunker()
        self.fed_any = False
        self._worker = asyncio.create_task(self._run(self._speech_id, self._queue))
        return self._speech_id

    def feed(self, text: str) -> None:
        if self._queue is None or self._chunker is None:
            return
        self.fed_any = True
        for sentence in self._chunker.feed(text):
            self._queue.put_nowait(sentence)

    def finish(self) -> None:
        if self._queue is None or self._chunker is None:
            return
        for sentence in self._chunker.flush():
            self._queue.put_nowait(sentence)
        self._queue.put_nowait(None)
        self._queue = None
        self._chunker = None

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
