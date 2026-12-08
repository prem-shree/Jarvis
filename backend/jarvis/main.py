"""FastAPI application factory and entry point.

Run with:  python -m jarvis.main   (from the backend/ directory)
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from jarvis.api import rest, voice, ws
from jarvis.brain.assistant import Assistant
from jarvis.brain.llm import LLMService
from jarvis.config import Settings, get_settings
from jarvis.core.activity import ActivityLogger
from jarvis.core.events import EventBus
from jarvis.storage.db import AsyncDatabase, Database
from jarvis.voice.engines import VoiceEngines

log = logging.getLogger("jarvis")


def create_app(
    settings: Settings | None = None,
    llm_client: Any | None = None,
    voice_engines: VoiceEngines | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.db_path)
        state = app.state
        state.settings = settings
        state.started_at = time.monotonic()
        state.bus = EventBus()
        state.db = AsyncDatabase(db)
        state.activity = ActivityLogger(state.db, state.bus)
        state.llm = LLMService(settings, client=llm_client)
        state.assistant = Assistant(settings, state.db, state.llm, state.activity)
        state.voice = voice_engines or VoiceEngines(settings)
        await state.voice.load_prefs(state.db)
        await state.activity.record(
            "system", "online",
            f"model={settings.model} key={'set' if settings.llm_configured else 'missing'}",
        )
        if not settings.llm_configured:
            log.warning("ANTHROPIC_API_KEY is not set; chat will fail until it is configured.")
        try:
            yield
        finally:
            db.close()

    app = FastAPI(title="JARVIS", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["*"],
    )
    app.include_router(rest.router)
    app.include_router(voice.router)
    app.include_router(ws.router)

    # Serve the built UI from the same origin when it exists (production mode).
    if (settings.frontend_dist / "index.html").exists():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="ui")
    return app


def run() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    settings = get_settings()
    if settings.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("Binding to %s exposes JARVIS beyond this machine.", settings.host)
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    run()
