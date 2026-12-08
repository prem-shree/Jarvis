"""WebSocket channel between the UI and the assistant.

Client -> server:
    {"type": "chat", "text": "...", "conversation_id": "<id or null>"}
    {"type": "cancel"}                      # interrupt the reply in progress
    {"type": "ping"}

Server -> client:
    hello, conversation, user_message, status{state}, delta{text}, done{message},
    cancelled, error{message}, activity{entry}, pong
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

log = logging.getLogger("jarvis.ws")
router = APIRouter()


def origin_allowed(origin: str | None, allowed: list[str]) -> bool:
    # Browsers always send Origin on WebSocket handshakes, and WebSockets are
    # not covered by CORS, so this check is what stops an arbitrary website
    # from driving JARVIS through the user's browser. Non-browser local
    # clients (scripts, tests) send no Origin.
    return origin is None or origin in allowed


class Session:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.app_state = ws.app.state
        self._send_lock = asyncio.Lock()
        self._turn: asyncio.Task | None = None

    async def send(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            await self.ws.send_json(payload)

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
                msg = await self.ws.receive_json()
                await self._dispatch(msg)
        except WebSocketDisconnect:
            pass
        finally:
            state.bus.unsubscribe(queue)
            forwarder.cancel()
            await self._cancel_turn()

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
            if await self._cancel_turn():
                await self.send({"type": "cancelled"})
                await self.send({"type": "status", "state": "idle"})
        elif kind == "chat":
            text = msg.get("text")
            conv_id = msg.get("conversation_id")
            if not isinstance(text, str) or (conv_id is not None and not isinstance(conv_id, str)):
                await self.send({"type": "error", "message": "Malformed chat message."})
                return
            # A new message interrupts any reply still in progress.
            if await self._cancel_turn():
                await self.send({"type": "cancelled"})
            self._turn = asyncio.create_task(self._run_turn(text, conv_id))
        else:
            await self.send({"type": "error", "message": f"Unknown message type: {kind!r}"})

    async def _run_turn(self, text: str, conv_id: str | None) -> None:
        try:
            async for event in self.app_state.assistant.handle_turn(text, conv_id):
                await self.send(event)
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
