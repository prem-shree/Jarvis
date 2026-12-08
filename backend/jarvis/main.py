"""FastAPI application factory and entry point.

Run with:  python -m jarvis.main   (from the backend/ directory)
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from jarvis.api import memory, rest, voice, ws
from jarvis.brain.assistant import Assistant
from jarvis.brain.llm import LLMService
from jarvis.config import Settings, get_settings
from jarvis.core.activity import ActivityLogger
from jarvis.core.events import EventBus
from jarvis.memory.service import MemoryService
from jarvis.memory.summariser import Summariser
from jarvis.storage.db import AsyncDatabase, Database
from jarvis.voice.engines import VoiceEngines

log = logging.getLogger("jarvis")


async def _preload_stt(voice: VoiceEngines) -> None:
    """Load Whisper (and run the GPU self-test) in the background at start-up,
    so the first spoken request isn't slowed by it. Loading only reads the
    model: the microphone is not touched."""
    stt = voice.stt
    if not getattr(stt, "available", False) or getattr(stt, "loaded", False):
        return
    try:
        await asyncio.to_thread(stt.load)
    except Exception as exc:  # shown again, with a fix, when the mic is switched on
        log.warning("Speech recognition preload failed: %s", exc)


def create_app(
    settings: Settings | None = None,
    llm_client: Any | None = None,
    voice_engines: VoiceEngines | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    # The UI served by this process must always be allowed to connect, also
    # on a non-default port (JARVIS_PORT).
    for origin in (f"http://127.0.0.1:{settings.port}", f"http://localhost:{settings.port}"):
        if origin not in settings.allowed_origins:
            settings.allowed_origins = [*settings.allowed_origins, origin]

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.db_path)
        state = app.state
        state.settings = settings
        state.started_at = time.monotonic()
        state.bus = EventBus()
        state.db = AsyncDatabase(db)
        state.activity = ActivityLogger(state.db, state.bus)
        state.memory = MemoryService(db, state.db, state.activity, state.bus)
        await state.memory.load()
        state.llm = LLMService(settings, client=llm_client)
        state.summariser = Summariser(settings, state.llm, state.memory, state.db)
        state.memory.forget.scrubber = state.summariser.scrub
        state.assistant = Assistant(settings, state.db, state.llm, state.activity, memory=state.memory,
                                    summariser=state.summariser)
        state.summariser.start()
        state.voice = voice_engines or VoiceEngines(settings)
        await state.voice.load_prefs(state.db)
        if settings.stt_preload:
            preload = asyncio.create_task(_preload_stt(state.voice))
        await state.activity.record(
            "system", "online",
            f"model={settings.model} key={'set' if settings.llm_configured else 'missing'}",
        )
        if not settings.llm_configured:
            log.warning("ANTHROPIC_API_KEY is not set; chat will fail until it is configured.")
        try:
            yield
        finally:
            if settings.stt_preload:
                preload.cancel()
            await state.summariser.close()
            await state.memory.close()
            db.close()

    app = FastAPI(title="JARVIS", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["*"],
    )
    app.include_router(rest.router)
    app.include_router(voice.router)
    app.include_router(memory.router)
    app.include_router(ws.router)

    # Serve the built UI from the same origin when it exists (production mode).
    if (settings.frontend_dist / "index.html").exists():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="ui")
    return app


def run(argv: list[str] | None = None) -> None:
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(prog="python -m jarvis.main")
    parser.add_argument("--open", action="store_true",
                        help="open the JARVIS window (Edge/Chrome app mode) once the server is up")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    settings = get_settings()
    if settings.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("Binding to %s exposes JARVIS beyond this machine.", settings.host)
    if args.open:
        from jarvis.launcher import open_when_ready, open_window, wait_until_up

        url = f"http://127.0.0.1:{settings.port}"
        profile = settings.db_path.parent / "browser-profile"
        if wait_until_up(url, timeout=0.5):
            # Already running (the window was closed, the server wasn't): just reopen it.
            log.info("JARVIS is already running; opened it in the %s.", open_window(url, profile))
            return
        open_when_ready(url, profile)
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    run()
