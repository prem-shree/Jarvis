"""AI reasoning: streams replies from Claude through the Anthropic SDK.

This module knows nothing about WebSockets or the database. It takes a
conversation history and yields ``LLMEvent`` objects, which keeps it easy to
test and lets later phases (voice, tools) reuse it.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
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


@dataclass
class LLMEvent:
    type: Literal["thinking", "delta", "done"]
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

    def request_params(self, history: Sequence[dict[str, Any]], spoken: bool = False) -> dict[str, Any]:
        s = self.settings
        messages = build_messages(history)
        if not messages:
            raise ValueError("conversation has no user message")
        # Per-turn context goes in a trailing system message so the persona
        # and history prefix stay cacheable.
        messages.append({"role": "system", "content": build_context_note(spoken=spoken)})
        params: dict[str, Any] = {
            "model": s.model,
            "max_tokens": s.max_tokens,
            "system": [{"type": "text", "text": self.persona, "cache_control": {"type": "ephemeral"}}],
            "messages": messages,
            "output_config": {"effort": s.effort},
        }
        if s.refusal_fallback:
            # If a safety classifier declines, the API re-runs the request on a
            # suitable fallback model inside the same call.
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    async def stream_reply(self, history: Sequence[dict[str, Any]], spoken: bool = False) -> AsyncIterator[LLMEvent]:
        """Yield thinking/delta events, then exactly one ``done`` event.

        Raises ``LLMUnavailable`` with a user-safe message on API failure.
        Cancelling the consuming task closes the HTTP stream.
        """
        params = self.request_params(history, spoken=spoken)
        client = self.client
        stream_fn = client.beta.messages.stream if "betas" in params else client.messages.stream
        try:
            async with stream_fn(**params) as stream:
                async for event in stream:
                    if event.type == "content_block_start" and event.content_block.type == "thinking":
                        yield LLMEvent("thinking")
                    elif event.type == "text":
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

        # Rebuild the text from the final message: authoritative even if a
        # fallback model took over part-way through the stream.
        text = "".join(b.text for b in final.content if getattr(b, "type", None) == "text")
        stop = final.stop_reason
        if stop == "refusal" and not text.strip():
            text = "I'm afraid I can't help with that one."
        elif stop == "max_tokens":
            text += "\n\n_(Reply truncated: it hit the length limit.)_"

        usage = getattr(final, "usage", None)
        yield LLMEvent(
            "done",
            text,
            {
                "model": getattr(final, "model", self.settings.model),
                "stop_reason": stop,
                "input_tokens": getattr(usage, "input_tokens", None),
                "output_tokens": getattr(usage, "output_tokens", None),
                "cache_read_tokens": getattr(usage, "cache_read_input_tokens", None),
            },
        )
