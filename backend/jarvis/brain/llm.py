"""AI reasoning: streams replies from Claude through the Anthropic SDK.

This module knows nothing about WebSockets or the database. It takes a
conversation history and yields ``LLMEvent`` objects, which keeps it easy to
test and lets later phases (voice, tools) reuse it.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import anthropic

from jarvis.brain.persona import build_context_note, build_persona
from jarvis.config import Settings

log = logging.getLogger("jarvis.llm")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
NO_CREDENTIALS = (
    "No API credentials found. Add ANTHROPIC_API_KEY to the .env file "
    "in the project root and restart the backend."
)


MAX_TOOL_ROUNDS = 4             # then the model must answer without tools

# (tool name, input) -> (result text, is_error, info for the caller)
ToolRunner = Callable[[str, Any], Awaitable[tuple[str, bool, Any]]]


@dataclass
class LLMEvent:
    type: Literal["thinking", "delta", "done", "tool"]
    text: str = ""
    info: dict[str, Any] = field(default_factory=dict)


class LLMUnavailable(RuntimeError):
    """The model can't be reached; ``str(exc)`` is safe to show the user."""


def build_messages(history: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn stored rows into API messages.

    Drops empty turns and any leading assistant turns (the API requires the
    first message to be from the user; a history window can cut mid-exchange).
    """
    msgs = [
        {"role": m["role"], "content": m["content"]}
        for m in history
        if m["role"] in ("user", "assistant") and m["content"].strip()
    ]
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def _friendly_error(exc: Exception) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return "My API credentials were rejected. Please check ANTHROPIC_API_KEY in the .env file."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "The API key doesn't have permission to use the configured model."
    if isinstance(exc, anthropic.NotFoundError):
        return "The configured model wasn't found. Check JARVIS_MODEL in the .env file."
    if isinstance(exc, anthropic.RateLimitError):
        return "I'm being rate limited by the API. Give it a moment and try again."
    if isinstance(exc, anthropic.BadRequestError):
        return f"The API rejected the request: {exc.message}"
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code and exc.status_code >= 500:
            return "The AI service is having trouble right now. Please try again shortly."
        return f"API error: {exc.message}"
    if isinstance(exc, anthropic.APIConnectionError):
        return "I can't reach the AI service. Please check the internet connection."
    msg = str(exc).lower()
    if "api_key" in msg or "auth" in msg or "credential" in msg:
        return NO_CREDENTIALS
    return "An unexpected error occurred while thinking. Details are in the backend log."


class LLMService:
    def __init__(self, settings: Settings, client: Any | None = None):
        self.settings = settings
        self._client = client
        self._init_error: str | None = None
        self.persona = build_persona(settings.assistant_name, settings.admin_title)
        self.persona_memory = build_persona(settings.assistant_name, settings.admin_title, memory=True)

    @property
    def client(self) -> Any:
        if self._client is None and self._init_error is None:
            try:
                key = self.settings.anthropic_api_key
                # With no key the SDK falls back to its own credential chain
                # (ANTHROPIC_AUTH_TOKEN, an `ant auth login` profile, ...).
                self._client = (
                    anthropic.AsyncAnthropic(api_key=key.get_secret_value())
                    if key and key.get_secret_value()
                    else anthropic.AsyncAnthropic()
                )
            except Exception as exc:  # no credentials anywhere
                log.warning("Anthropic client unavailable: %s", exc)
                self._init_error = NO_CREDENTIALS
        if self._client is None:
            raise LLMUnavailable(self._init_error or "LLM client unavailable")
        return self._client

    def request_params(self, history: Sequence[dict[str, Any]], spoken: bool = False,
                       tools: list[dict[str, Any]] | None = None, extra_context: str = "") -> dict[str, Any]:
        """The request body. With memory off (no tools, no extra context) it is
        exactly the Phase 3 request."""
        s = self.settings
        messages = build_messages(history)
        if not messages:
            raise ValueError("conversation has no user message")
        # Per-turn context goes in a trailing system message so the persona
        # and history prefix stay cacheable.
        note = build_context_note(spoken=spoken)
        if extra_context:
            note += "\n\n" + extra_context
        messages.append({"role": "system", "content": note})
        persona = self.persona_memory if tools else self.persona
        params: dict[str, Any] = {
            "model": s.model,
            "max_tokens": s.max_tokens,
            "system": [{"type": "text", "text": persona, "cache_control": {"type": "ephemeral"}}],
            "messages": messages,
            "output_config": {"effort": s.effort},
        }
        if tools:
            params["tools"] = tools
        if s.refusal_fallback:
            # If a safety classifier declines, the API re-runs the request on a
            # suitable fallback model inside the same call.
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    async def stream_reply(self, history: Sequence[dict[str, Any]], spoken: bool = False,
                           tools: list[dict[str, Any]] | None = None, extra_context: str = "",
                           run_tool: ToolRunner | None = None) -> AsyncIterator[LLMEvent]:
        """Yield thinking/delta/tool events, then exactly one ``done`` event.

        With ``tools`` this is a manual tool loop: each round's assistant
        content (thinking blocks included) is appended unchanged, followed by
        ONE user message with all tool results, at most MAX_TOOL_ROUNDS times.
        Tools never run when a round stopped at max_tokens or was refused.
        Raises ``LLMUnavailable`` with a user-safe message on API failure.
        Cancelling the consuming task closes the HTTP stream.
        """
        params = self.request_params(history, spoken=spoken, tools=tools, extra_context=extra_context)
        client = self.client
        stream_fn = client.beta.messages.stream if "betas" in params else client.messages.stream
        texts: list[str] = []
        usage_in = usage_out = cache_read = 0
        rounds = 0
        while True:
            final = None
            sep_sent = False     # a blank line between text of successive rounds
            try:
                async with stream_fn(**params) as stream:
                    async for event in stream:
                        if event.type == "content_block_start" and event.content_block.type == "thinking":
                            yield LLMEvent("thinking")
                        elif event.type == "text":
                            if rounds and texts and not sep_sent:
                                sep_sent = True
                                yield LLMEvent("delta", "\n\n")
                            yield LLMEvent("delta", event.text)
                    final = await stream.get_final_message()
            except anthropic.AnthropicError as exc:
                log.warning("LLM request failed: %r", exc)
                raise LLMUnavailable(_friendly_error(exc)) from exc
            except TypeError as exc:
                # The SDK raises TypeError when it finds no credentials at all.
                if "authentication" not in str(exc).lower():
                    raise
                log.warning("No Anthropic credentials configured")
                raise LLMUnavailable(NO_CREDENTIALS) from exc
            usage = getattr(final, "usage", None)
            usage_in += getattr(usage, "input_tokens", 0) or 0
            usage_out += getattr(usage, "output_tokens", 0) or 0
            cache_read += getattr(usage, "cache_read_input_tokens", 0) or 0
            # Rebuild the text from the final message: authoritative even if a
            # fallback model took over part-way through the stream.
            round_text = "".join(b.text for b in final.content if getattr(b, "type", None) == "text")
            if round_text.strip():
                texts.append(round_text)
            calls = [b for b in final.content if getattr(b, "type", None) == "tool_use"]
            if not (tools and run_tool and final.stop_reason == "tool_use" and calls):
                break
            if rounds >= MAX_TOOL_ROUNDS:
                break        # the cap holds even if a model ignores tool_choice "none"
            results = []
            for call in calls:
                content, is_error, info = await run_tool(call.name, call.input)
                yield LLMEvent("tool", call.name, {"outcome": info})
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": content,
                                **({"is_error": True} if is_error else {})})
            rounds += 1
            # Append-only within the turn: the assistant content exactly as
            # received, then one user message carrying every tool result.
            params["messages"] = [*params["messages"], {"role": "assistant", "content": final.content},
                                  {"role": "user", "content": results}]
            if rounds >= MAX_TOOL_ROUNDS:
                params["tool_choice"] = {"type": "none"}     # answer now, without more tools

        text = "\n\n".join(t.strip() for t in texts) if len(texts) > 1 else (texts[0] if texts else "")
        stop = final.stop_reason
        if stop == "refusal" and not text.strip():
            text = "I'm afraid I can't help with that one."
        elif stop == "tool_use" and not text.strip():
            text = "I couldn't finish that within my tool limit. Could you try asking more specifically?"
        elif stop == "max_tokens":
            text += "\n\n_(Reply truncated: it hit the length limit.)_"

        yield LLMEvent(
            "done",
            text,
            {
                "model": getattr(final, "model", self.settings.model),
                "stop_reason": stop,
                "input_tokens": usage_in,
                "output_tokens": usage_out,
                "cache_read_tokens": cache_read,
                **({"tool_rounds": rounds} if rounds else {}),
            },
        )
