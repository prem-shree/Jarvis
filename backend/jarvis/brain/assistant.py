"""Conversation orchestrator: one user turn in, a stream of UI events out.

Owns the turn lifecycle (persist the user's message, build context, stream
the model, persist the reply, log activity, handle interruption) so that the
transport layer (WebSocket today, voice pipeline later) stays thin.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

from jarvis.brain.llm import LLMService, LLMUnavailable
from jarvis.config import Settings
from jarvis.core.activity import ActivityLogger
from jarvis.memory import intent as intent_mod
from jarvis.memory.context import MemoryContext
from jarvis.memory.gate import TOOLS, Gatekeeper
from jarvis.storage.db import AsyncDatabase

MAX_INPUT_CHARS = 32_000
MEMORY_OFF_NOTICE = "Memory is switched off. You can turn it on in the Memory panel."


def make_title(text: str, limit: int = 60) -> str:
    title = " ".join(text.split())
    return title if len(title) <= limit else title[: limit - 1].rstrip() + "…"


class Assistant:
    def __init__(self, settings: Settings, db: AsyncDatabase, llm: LLMService, activity: ActivityLogger,
                 memory=None, summariser=None):
        self.settings = settings
        self.summariser = summariser     # Summariser (Phase 4 milestone 5); None = no summaries
        self.db = db
        self.llm = llm
        self.activity = activity
        self.memory = memory             # MemoryService (Phase 4); None = no memory at all

    async def handle_turn(
        self, text: str, conversation_id: str | None, spoken: bool = False, session_id: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        text = text.strip()
        if not text:
            yield {"type": "error", "message": "Empty message."}
            return
        if len(text) > MAX_INPUT_CHARS:
            yield {"type": "error", "message": f"Message too long (max {MAX_INPUT_CHARS:,} characters)."}
            return

        conv = await self.db.get_conversation(conversation_id) if conversation_id else None
        new_session = conv is None
        if conv is None:
            conv = await self.db.create_conversation(make_title(text))
            await self.activity.record("conversation", "started", conv["title"])
        yield {"type": "conversation", "conversation": conv}

        user_msg = await self.db.add_message(conv["id"], "user", text, {"source": "voice"} if spoken else None)
        yield {"type": "user_message", "message": user_msg}

        history = await self.db.get_messages(conv["id"], limit=self.settings.history_messages)
        # Memory is checked at the start of every turn. Off: no tools, no memory
        # context, exactly the Phase 3 request.
        gate: Gatekeeper | None = None
        llm_kwargs: dict[str, Any] = {}
        used: list[int] = []
        digests_used: list[str] = []
        if self.memory is not None and self.memory.enabled:
            gate = Gatekeeper(self.memory, text, conv["id"], user_msg["id"], session_id)
            llm_kwargs = {"tools": TOOLS, "run_tool": self._tool_runner(gate)}
            previous = next((m["content"] for m in reversed(history[:-1]) if m["role"] == "assistant"), None)
            # A rolling summary (section 6.1) replaces the plain window when it
            # covers the start of the conversation and fits the budget.
            rolled = (await self.summariser.history(conv["id"], self.settings.history_messages)
                      if self.summariser is not None else None)
            ctx = await MemoryContext(self.memory).build(text, previous, conv["id"],
                                                         rolling=rolled[0] if rolled else "")
            if rolled and ctx.rolling:
                history = rolled[1]
            if ctx.block:
                llm_kwargs["extra_context"] = ctx.block
                used += ctx.memory_ids
                digests_used = ctx.digest_ids
        ops: list[dict[str, Any]] = []
        started = time.perf_counter()
        first_token_at: float | None = None
        parts: list[str] = []
        yield {"type": "status", "state": "processing"}

        try:
            async for ev in self.llm.stream_reply(history, spoken=spoken, **llm_kwargs):
                if ev.type == "tool":
                    outcome = ev.info["outcome"]
                    ops += outcome.ops
                    used += [i for i in outcome.used_ids if i not in used]
                    for event in outcome.events:
                        yield event
                elif ev.type == "thinking":
                    yield {"type": "status", "state": "thinking"}
                elif ev.type == "delta":
                    if first_token_at is None:
                        first_token_at = time.perf_counter()
                        yield {"type": "status", "state": "responding"}
                    parts.append(ev.text)
                    yield {"type": "delta", "text": ev.text}
                elif ev.type == "done":
                    elapsed = time.perf_counter() - started
                    meta = {
                        **ev.info,
                        "latency_ms": round(elapsed * 1000),
                        "first_token_ms": round((first_token_at - started) * 1000) if first_token_at else None,
                    }
                    if ops:
                        meta["memory_ops"] = ops        # ids only: no memory text in chat history
                    if used:
                        meta["memory_ids"] = used       # "Used N memories": exactly these
                    if digests_used:
                        meta["digest_ids"] = digests_used
                    reply = await self.db.add_message(conv["id"], "assistant", ev.text, meta)
                    await self.activity.record(
                        "ai", "replied",
                        f"{meta.get('output_tokens') or '?'} tokens in {elapsed:.1f}s",
                    )
                    yield {"type": "done", "message": reply}
                    if gate is not None and self.summariser is not None:
                        await self.summariser.after_turn(conv["id"], new_session)
                    if gate is None and self.memory is not None and intent_mod.detect(text).remember:
                        # Shown in the chat only (never spoken); the request itself was unchanged.
                        yield {"type": "memory_notice", "message": MEMORY_OFF_NOTICE}
        except asyncio.CancelledError:
            # Interrupted by the user: keep what was said so context stays coherent.
            partial = "".join(parts).strip()
            if partial:
                await asyncio.shield(
                    self.db.add_message(conv["id"], "assistant", partial + " …", {"interrupted": True})
                )
            await asyncio.shield(self.activity.record("ai", "interrupted", "Reply stopped by user"))
            raise
        except LLMUnavailable as exc:
            await self.activity.record("ai", "error", str(exc), status="error")
            yield {"type": "error", "message": str(exc)}

    @staticmethod
    def _tool_runner(gate: Gatekeeper):
        async def run(name: str, raw: Any):
            outcome = await gate.run(name, raw)
            return outcome.content, outcome.is_error, outcome
        return run
