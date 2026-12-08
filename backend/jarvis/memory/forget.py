"""ForgetRequest: every deletion is previewed, confirmed, then undoable (D4, D5).

Flow: ``create`` resolves exactly what would be affected and returns a preview
(nothing is deleted). ``confirm`` re-checks the list and deletes; the deleted
rows stay in RAM only for 10 seconds so ``undo`` can restore them. ``cancel``
(and closing the card in any way) invalidates the request for good: a later
confirmation of the same id is refused (section 4.5f).

There is deliberately no other way to delete memories.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from jarvis.storage.db import AsyncDatabase

log = logging.getLogger("jarvis.memory.forget")

REQUEST_TTL_S = 600.0         # a confirmation card expires after 10 minutes
UNDO_TTL_S = 10.0             # the undo window
TYPED_CONFIRMATION = "FORGET"  # "forget everything" needs this typed

Publish = Callable[[dict[str, Any]], None]
Record = Callable[..., Awaitable[None]]
# (snapshot of affected summaries, subject) -> {conversation_id: replacement fields}
Scrubber = Callable[[list[dict[str, Any]], str], Awaitable[dict[str, dict]]]


class ForgetInvalid(Exception):
    """The request is closed, expired, unknown or belongs to someone else."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass
class ForgetRequest:
    id: str
    about: str | None
    ids: list[int] | None
    everything: bool
    origin: str                     # panel | chat
    session_id: str | None          # the connection that opened it (voice answers are bound to it)
    conversation_id: str | None
    subject_named: str | None       # what the user said aloud/typed, for the spoken summary
    preview: dict[str, Any]
    created: float
    expires: float
    state: str = "open"             # open | confirmed | cancelled | expired
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    voice: Any = None               # AnswerWindow for a spoken answer (at most one, ever)
    typed: Any = None               # AnswerWindow for a typed answer (at most one, ever)

    @property
    def item_count(self) -> int:
        return len(self.preview["memories"]) + len(self.preview["pending"])

    def key(self) -> tuple:
        p = self.preview
        return (tuple(m["id"] for m in p["memories"]), tuple(m["id"] for m in p["pending"]),
                tuple(s["conversation_id"] for s in p["summaries"]))


@dataclass
class UndoEntry:
    id: str
    kind: str                       # forget | save | edit | discard
    label: str
    data: Any
    expires: float


class ForgetManager:
    def __init__(self, store: AsyncDatabase, record: Record, publish: Publish,
                 clock: Callable[[], float] = time.monotonic):
        self.store = store
        self.record = record
        self.publish = publish
        self.clock = clock
        self.scrubber: Scrubber | None = None    # milestone 5 rewrites summaries; else they're deleted
        self.requests: dict[str, ForgetRequest] = {}
        self.undo_buffer: dict[str, UndoEntry] = {}
        self.listeners: list[Callable[[ForgetRequest, str], Awaitable[None]]] = []  # on close

    # ------------------------------------------------------------ public view
    def public(self, req: ForgetRequest) -> dict[str, Any]:
        def item(m: dict[str, Any]) -> dict[str, Any]:
            return {k: m.get(k) for k in ("id", "kind", "subject", "content", "sensitive", "status",
                                          "created_at")}
        p = req.preview
        return {
            "request_id": req.id,
            "about": req.about,
            "everything": req.everything,
            "origin": req.origin,
            "memories": [item(m) for m in p["memories"]],
            "pending": [item(m) for m in p["pending"]],
            "summaries": p["summaries"],
            "expires_in": max(0, round(req.expires - self.clock())),
            "requires_typed": TYPED_CONFIRMATION if req.everything else None,
            "conversations_deleted": False,
        }

    # ----------------------------------------------------------------- create
    async def create(self, *, ids: list[int] | None = None, about: str | None = None, everything: bool = False,
                     origin: str = "panel", session_id: str | None = None,
                     conversation_id: str | None = None, subject_named: str | None = None) -> ForgetRequest | None:
        """Preview a deletion. Returns None when nothing matches."""
        await self.sweep()
        preview = await self.store.resolve(ids=ids, about=about, everything=everything)
        if not (preview["memories"] or preview["pending"] or (everything and preview["summaries"])):
            return None
        now = self.clock()
        req = ForgetRequest(id=uuid.uuid4().hex, about=about, ids=ids, everything=everything, origin=origin,
                            session_id=session_id, conversation_id=conversation_id, subject_named=subject_named,
                            preview=preview, created=now, expires=now + REQUEST_TTL_S)
        self.requests[req.id] = req
        await self.record("memory", "forget requested",
                          f"{req.item_count} item{'s' if req.item_count != 1 else ''}"
                          + (", everything" if everything else ""))
        return req

    def get(self, request_id: str) -> ForgetRequest | None:
        req = self.requests.get(request_id)
        if req is not None and req.state == "open" and self.clock() >= req.expires:
            return req    # still present; confirm/sweep turns it into "expired"
        return req

    # ---------------------------------------------------------------- confirm
    async def confirm(self, request_id: str, *, via: str = "button", typed: str | None = None,
                      confidence: float | None = None, session_id: str | None = None,
                      window: Any = None) -> dict[str, Any]:
        """Execute a confirmed deletion.

        Returns {"status": "deleted", ...} or {"status": "changed", "request": ...}
        when the affected list changed since the preview (the new list must be
        confirmed again). Raises ForgetInvalid for closed/expired/unknown ids.
        """
        req = self.requests.get(request_id)
        if req is None:
            raise ForgetInvalid("unknown", "This confirmation is no longer valid. Nothing was deleted.")
        async with req.lock:
            if req.state != "open":
                raise ForgetInvalid(req.state, "This confirmation is no longer valid. Nothing was deleted.")
            if self.clock() >= req.expires:
                await self._close(req, "expired")
                raise ForgetInvalid("expired", "This confirmation expired. Nothing was deleted; ask again.")
            if via in ("voice", "typed") and (session_id is None or session_id != req.session_id):
                raise ForgetInvalid("session", "An answer only counts on the screen that asked.")
            if via in ("voice", "typed"):
                # The answer must come through this request's own, still-live window.
                slot = req.voice if via == "voice" else req.typed
                if window is None or slot is not window or window.state != "answering":
                    raise ForgetInvalid("window", "That answer no longer counts. Nothing was deleted.")
                if req.everything:
                    raise ForgetInvalid("typed", f"Type {TYPED_CONFIRMATION} to confirm deleting everything.")
            if req.everything and (typed or "").strip() != TYPED_CONFIRMATION:
                raise ForgetInvalid("typed", f"Type {TYPED_CONFIRMATION} to confirm deleting everything.")
            fresh = await self.store.resolve(ids=req.ids, about=req.about, everything=req.everything)
            before = req.key()
            req.preview = fresh
            if req.key() != before:
                req.expires = self.clock() + REQUEST_TTL_S
                self.publish({"type": "memory_forget_request", "request": self.public(req), "changed": True})
                return {"status": "changed", "request": self.public(req)}
            if not (fresh["memories"] or fresh["pending"] or fresh["summaries"]):
                await self._close(req, "empty")
                return {"status": "deleted", "count": 0, "undo_id": None}

            mem_ids = [m["id"] for m in fresh["memories"] + fresh["pending"]]
            sum_ids = [s["conversation_id"] for s in fresh["summaries"]]
            snap = await self.store.snapshot(mem_ids, sum_ids)
            replacements: dict[str, dict] = {}
            if self.scrubber is not None and snap["summaries"] and not req.everything:
                subject = req.about or ", ".join(sorted({m["subject"] for m in snap["memories"] if m["subject"]}))
                try:
                    replacements = await self.scrubber(snap["summaries"], subject)
                except Exception:
                    log.exception("summary scrub failed; affected summaries are deleted instead")
                    replacements = {}
            await self.store.delete_snapshot(snap, replacements, vacuum=req.everything)
            req.state = "confirmed"
            self.requests.pop(req.id, None)
            for w in (req.voice, req.typed):
                if w is not None:
                    w.close("confirmed")

            n = len(mem_ids)
            how = {"button": "by button", "typed": "by typing"}.get(via, via)
            if via == "voice":
                how = f"by voice, confidence {confidence:.2f}" if confidence is not None else "by voice"
            await self.record("memory", "forget confirmed",
                              f"{n} item{'s' if n != 1 else ''}, {len(sum_ids)} summar{'ies' if len(sum_ids) != 1 else 'y'} ({how})")
            undo_id = None
            if not req.everything:
                undo_id = self.add_undo("forget", f"Forgot {n} memor{'ies' if n != 1 else 'y'}", snap)
            self.publish({"type": "memory_changed", "op": "deleted", "ids": mem_ids})
            self.publish({"type": "memory_forget_closed", "request_id": req.id, "reason": "confirmed"})
            for cb in list(self.listeners):
                await cb(req, "confirmed")
            if undo_id:
                self.publish({"type": "memory_undo", "undo_id": undo_id,
                              "label": self.undo_buffer[undo_id].label, "expires_in": UNDO_TTL_S})
            return {"status": "deleted", "count": n, "summaries": len(sum_ids), "undo_id": undo_id,
                    "expires_in": UNDO_TTL_S if undo_id else 0}

    # ----------------------------------------------------------------- cancel
    async def cancel(self, request_id: str, reason: str = "closed") -> bool:
        req = self.requests.get(request_id)
        if req is None:
            return False
        async with req.lock:
            if req.state != "open":
                return False
            await self._close(req, reason)
        return True

    async def cancel_where(self, pred: Callable[[ForgetRequest], bool], reason: str) -> int:
        n = 0
        for req in list(self.requests.values()):
            if pred(req) and await self.cancel(req.id, reason):
                n += 1
        return n

    async def _close(self, req: ForgetRequest, reason: str) -> None:
        """Invalidate a request (caller holds its lock): its id, preview and any
        voice window are discarded together."""
        req.state = "expired" if reason == "expired" else "cancelled"
        self.requests.pop(req.id, None)
        for w in (req.voice, req.typed):
            if w is not None:
                w.close("card_closed")
        label = {"expired": "expired", "voice": "by voice", "by voice": "by voice",
                 "by typing": "by typing"}.get(reason, "closed")
        if reason != "empty":
            await self.record("memory", "forget cancelled", f"({label})")
        self.publish({"type": "memory_forget_closed", "request_id": req.id, "reason": reason})
        for cb in list(self.listeners):
            await cb(req, reason)

    async def sweep(self) -> None:
        now = self.clock()
        for req in list(self.requests.values()):
            if req.state == "open" and now >= req.expires:
                async with req.lock:
                    if req.state == "open":
                        await self._close(req, "expired")
        for uid, entry in list(self.undo_buffer.items()):
            if now >= entry.expires:
                self.undo_buffer.pop(uid, None)    # gone for good: the data was only in RAM

    # ------------------------------------------------------------------- undo
    def add_undo(self, kind: str, label: str, data: Any) -> str:
        uid = uuid.uuid4().hex
        self.undo_buffer[uid] = UndoEntry(uid, kind, label, data, self.clock() + UNDO_TTL_S)
        try:
            asyncio.get_running_loop().call_later(UNDO_TTL_S + 0.5, self._expire_undo, uid)
        except RuntimeError:
            pass
        return uid

    def _expire_undo(self, uid: str) -> None:
        entry = self.undo_buffer.get(uid)
        if entry is not None and self.clock() >= entry.expires:
            self.undo_buffer.pop(uid, None)

    async def undo(self, undo_id: str) -> dict[str, Any]:
        entry = self.undo_buffer.pop(undo_id, None)
        if entry is None or self.clock() >= entry.expires:
            raise ForgetInvalid("undo_expired", "The undo window has passed.")
        if entry.kind in ("forget", "discard"):
            await self.store.restore_snapshot(entry.data)
            ids = [m["id"] for m in entry.data["memories"]]
            await self.record("memory", "forget undone" if entry.kind == "forget" else "suggestion restored",
                              f"{len(ids)} item{'s' if len(ids) != 1 else ''}")
            self.publish({"type": "memory_changed", "op": "restored", "ids": ids})
            return {"status": "restored", "ids": ids}
        if entry.kind == "save":
            # Undoing a save you just made: the click is the confirmation (section 4.2).
            snap = await self.store.snapshot([entry.data["id"]], [])
            await self.store.delete_snapshot(snap)
            await self.record("memory", "save undone", f"#{entry.data['id']}")
            self.publish({"type": "memory_changed", "op": "deleted", "ids": [entry.data["id"]]})
            return {"status": "removed", "ids": [entry.data["id"]]}
        if entry.kind == "edit":
            b = entry.data
            await self.store.update(b["id"], changed_by="revert", content=b["content"], kind=b["kind"],
                                    subject=b["subject"], pinned=b["pinned"], sensitive=b["sensitive"])
            await self.record("memory", "edit undone", f"#{b['id']}")
            self.publish({"type": "memory_changed", "op": "updated", "ids": [b["id"]]})
            return {"status": "reverted", "ids": [b["id"]]}
        raise ForgetInvalid("undo_unknown", "Unknown undo action.")
