"""Activity log: a durable, user-visible record of what JARVIS did and why."""

from __future__ import annotations

import logging

from jarvis.core.events import EventBus
from jarvis.storage.db import AsyncDatabase

log = logging.getLogger("jarvis.activity")


class ActivityLogger:
    def __init__(self, db: AsyncDatabase, bus: EventBus):
        self._db = db
        self._bus = bus

    async def record(self, category: str, action: str, detail: str = "", status: str = "ok") -> None:
        try:
            entry = await self._db.log_activity(category, action, detail, status)
        except Exception:  # logging must never take the assistant down
            log.exception("failed to persist activity entry")
            return
        log.info("[%s] %s %s (%s)", category, action, detail, status)
        self._bus.publish({"type": "activity", "entry": entry})
