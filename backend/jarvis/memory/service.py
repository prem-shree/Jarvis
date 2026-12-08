"""MemoryService: the memory subsystem as the rest of the app sees it.

Holds the preferences, the store (async facade) and the ForgetManager, and
logs every change to the activity log as events and counts only, never memory
text (section 7.5), so forgotten content can't survive in the log.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from jarvis.core.activity import ActivityLogger
from jarvis.core.events import EventBus
from jarvis.memory.forget import ForgetManager
from jarvis.memory.prefs import SETTINGS_KEY, MemoryPrefs, MemoryPrefsPatch
from jarvis.memory.store import MemoryRefused, MemoryStore
from jarvis.storage.db import AsyncDatabase, Database

log = logging.getLogger("jarvis.memory")

SWEEP_EVERY_S = 15.0


class PrefsRefused(ValueError):
    pass


class MemoryService:
    def __init__(self, db: Database, adb: AsyncDatabase, activity: ActivityLogger, bus: EventBus):
        self.adb = adb
        self.activity = activity
        self.bus = bus
        self.store = AsyncDatabase(MemoryStore(db))     # every call runs on a worker thread
        self.prefs = MemoryPrefs()
        self.forget = ForgetManager(self.store, activity.record, bus.publish)
        self._sweeper: asyncio.Task | None = None

    async def load(self) -> None:
        stored = await self.adb.get_setting(SETTINGS_KEY, None)
        try:
            self.prefs = MemoryPrefs(**(stored or {}))
        except ValueError:
            log.warning("invalid memory_prefs in the database; using defaults (memory off)")
            self.prefs = MemoryPrefs()
        self._sweeper = asyncio.create_task(self._sweep_loop())

    async def close(self) -> None:
        if self._sweeper:
            self._sweeper.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._sweeper

    async def _sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_EVERY_S)
            with contextlib.suppress(Exception):
                await self.forget.sweep()
                lapsed = await self.store.expire_pending() if self.prefs.pending_days else []
                if lapsed:
                    await self.activity.record("memory", "suggestions lapsed", f"{len(lapsed)} unreviewed")
                    self.bus.publish({"type": "memory_changed", "op": "deleted", "ids": lapsed})

    @property
    def enabled(self) -> bool:
        return self.prefs.enabled

    async def update_prefs(self, patch: MemoryPrefsPatch) -> MemoryPrefs:
        changes = patch.model_dump(exclude_none=True)
        ack = changes.pop("voice_confirm_acknowledged", None)
        if changes.get("voice_confirm_deletions") and not self.prefs.voice_confirm_deletions and ack is not True:
            # Only the explanation dialog (which states this is not identity
            # verification) may turn spoken confirmation on.
            raise PrefsRefused("Spoken confirmation can only be enabled from its explanation dialog.")
        before = self.prefs
        self.prefs = before.model_copy(update=changes)
        await self.adb.set_setting(SETTINGS_KEY, self.prefs.model_dump())
        if self.prefs.enabled != before.enabled:
            await self.activity.record("memory", "memory enabled" if self.prefs.enabled else "memory disabled",
                                       "" if self.prefs.enabled else "nothing deleted")
            if not self.prefs.enabled:
                # Section 4.5f: turning memory off closes any open confirmation card.
                await self.forget.cancel_where(lambda r: True, "memory_off")
        if self.prefs.voice_confirm_deletions != before.voice_confirm_deletions:
            await self.activity.record(
                "memory", "voice confirmation enabled" if self.prefs.voice_confirm_deletions
                else "voice confirmation disabled",
                "not identity verification; the on-screen button stays available"
                if self.prefs.voice_confirm_deletions else "on-screen button only")
            if not self.prefs.voice_confirm_deletions:
                for req in list(self.forget.requests.values()):
                    if req.voice is not None:
                        req.voice.close("disabled")
        other = [k for k in changes if k not in ("enabled", "voice_confirm_deletions")
                 and getattr(before, k) != getattr(self.prefs, k)]
        if other:
            await self.activity.record("settings", "memory settings updated", ", ".join(other))
        self.bus.publish({"type": "memory_settings", "settings": self.prefs.model_dump()})
        return self.prefs

    # ------------------------------------------------------------ write paths
    async def add_manual(self, content: str, kind: str, subject: str, sensitive: bool, pinned: bool) -> dict:
        if not self.enabled:
            raise MemoryRefused("Memory is switched off. Turn it on to add memories.")
        mem = await self.store.add(content, kind, subject, status="active", origin="manual",
                                   sensitive=sensitive, pinned=pinned)
        if "duplicate_of" not in mem:
            await self.activity.record("memory", "memory saved", f"#{mem['id']} (manual)")
            self.bus.publish({"type": "memory_changed", "op": "created", "ids": [mem["id"]]})
        return mem

    async def edit(self, memory_id: int, changed_by: str = "panel", **fields: Any) -> tuple[dict, dict, str | None]:
        before, after = await self.store.update(memory_id, changed_by=changed_by, **fields)
        undo_id = None
        if before != after:
            await self.activity.record("memory", "memory updated", f"#{memory_id}")
            undo_id = self.forget.add_undo("edit", "Updated", before)
            self.bus.publish({"type": "memory_changed", "op": "updated", "ids": [memory_id]})
        return before, after, undo_id

    async def approve(self, memory_id: int) -> dict:
        if not self.enabled:
            raise MemoryRefused("Memory is switched off. Turn it on to keep suggestions.")
        mem = await self.store.approve(memory_id)
        await self.activity.record("memory", "suggestion approved", f"#{mem['id']}")
        self.bus.publish({"type": "memory_changed", "op": "approved", "ids": [memory_id, mem["id"]]})
        return mem

    async def discard(self, memory_id: int) -> str:
        snap = await self.store.discard_proposal(memory_id)
        await self.activity.record("memory", "suggestion discarded", f"#{memory_id}")
        self.bus.publish({"type": "memory_changed", "op": "deleted", "ids": [memory_id]})
        return self.forget.add_undo("discard", "Suggestion discarded", snap)
