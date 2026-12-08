"""A stand-in for the Anthropic async client that replays scripted streams."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace as NS


def text_events(*chunks: str, thinking: bool = True):
    events = []
    if thinking:
        events.append(NS(type="content_block_start", content_block=NS(type="thinking")))
    events.append(NS(type="content_block_start", content_block=NS(type="text")))
    events += [NS(type="text", text=c) for c in chunks]
    return events


class FakeStream:
    def __init__(self, events, final, delay: float = 0.0, error: Exception | None = None):
        self.events, self.final, self.delay, self.error = events, final, delay, error
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True
        return False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        if self.error:
            raise self.error
        for e in self.events:
            if self.delay:
                await asyncio.sleep(self.delay)
            yield e

    async def get_final_message(self):
        return self.final


class FakeClient:
    """Each call to stream() pops the next scripted reply."""

    def __init__(self):
        self.calls: list[dict] = []
        self.scripts: list[dict] = []
        self.streams: list[FakeStream] = []
        self.beta = NS(messages=NS(stream=self._stream))
        self.messages = NS(stream=self._stream, create=self._create)
        # Non-streaming requests (session summaries): scripted separately.
        self.created: list[dict] = []
        self.create_scripts: list[dict] = []

    def script_json(self, output, stop_reason: str = "end_turn", error: Exception | None = None,
                    gate: asyncio.Event | None = None):
        """The next messages.create() returns `output` (a dict is JSON-encoded) as its text."""
        self.create_scripts.append(dict(output=output, stop_reason=stop_reason, error=error, gate=gate))
        return self

    async def _create(self, **params):
        self.created.append(params)
        if not self.create_scripts:
            raise RuntimeError("no scripted messages.create reply")
        s = self.create_scripts.pop(0)
        if s["gate"] is not None:
            await s["gate"].wait()
        if s["error"]:
            raise s["error"]
        text = s["output"] if isinstance(s["output"], str) else json.dumps(s["output"])
        content = [NS(type="thinking", thinking="")]
        if s["stop_reason"] != "refusal":
            content.append(NS(type="text", text=text))
        return NS(content=content, stop_reason=s["stop_reason"], model=params["model"],
                  usage=NS(input_tokens=1200, output_tokens=300))

    def script(self, *chunks: str, stop_reason: str = "end_turn", delay: float = 0.0,
               error: Exception | None = None, final_text: str | None = None,
               tool_calls: list[tuple[str, dict]] | None = None):
        """tool_calls: [(name, input), ...] -> the reply ends with tool_use blocks."""
        if tool_calls and stop_reason == "end_turn":
            stop_reason = "tool_use"
        self.scripts.append(dict(chunks=chunks, stop_reason=stop_reason, delay=delay,
                                 error=error, final_text=final_text, tool_calls=tool_calls or []))
        return self

    def _stream(self, **params):
        self.calls.append(params)
        s = self.scripts.pop(0) if self.scripts else dict(chunks=("ok",), stop_reason="end_turn",
                                                          delay=0.0, error=None, final_text=None)
        text = s["final_text"] if s["final_text"] is not None else "".join(s["chunks"])
        content = [NS(type="thinking", thinking="")] + ([NS(type="text", text=text)] if text else [])
        for i, (name, inp) in enumerate(s.get("tool_calls") or []):
            content.append(NS(type="tool_use", id=f"toolu_{len(self.calls)}_{i}", name=name, input=inp))
        final = NS(
            content=content if (text or s.get("tool_calls")) else [],
            stop_reason=s["stop_reason"],
            model=params["model"],
            usage=NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0),
        )
        stream = FakeStream(text_events(*s["chunks"]), final, s["delay"], s["error"])
        self.streams.append(stream)
        return stream
