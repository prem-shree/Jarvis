"""REST endpoints for memory (/api/memory). Same origin and CORS rules as the
rest of the API. There is no endpoint that deletes memories without a
ForgetRequest (preview -> confirm -> undo)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from jarvis.memory.forget import ForgetInvalid
from jarvis.memory.prefs import MemoryPrefs, MemoryPrefsPatch
from jarvis.memory.service import MemoryService, PrefsRefused
from jarvis.memory.store import KINDS, MemoryRefused, NotFound

router = APIRouter(prefix="/api/memory")
Kind = Literal["profile", "preference", "person", "project", "routine", "fact"]


def svc(request: Request) -> MemoryService:
    return request.app.state.memory


class NewMemory(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    kind: Kind = "fact"
    subject: str = Field("", max_length=500)
    sensitive: bool = False
    pinned: bool = False


class MemoryPatch(BaseModel):
    content: str | None = Field(None, max_length=2000)
    kind: Kind | None = None
    subject: str | None = Field(None, max_length=500)
    pinned: bool | None = None
    sensitive: bool | None = None
    status: Literal["active"] | None = None      # approves a pending suggestion


class ForgetBody(BaseModel):
    ids: list[int] | None = Field(None, max_length=5000)
    about: str | None = Field(None, max_length=200)
    all: bool = False


class ConfirmBody(BaseModel):
    typed: str | None = Field(None, max_length=20)


class SummaryPatch(BaseModel):
    excluded: bool | None = None
    rolling: str | None = Field(None, max_length=20000)
    summary: str | None = Field(None, max_length=4000)


def _refused(exc: Exception) -> HTTPException:
    return HTTPException(422, str(exc))


@router.get("")
async def list_memories(request: Request, q: str | None = Query(None, max_length=200),
                        kind: Kind | None = None, status: Literal["active", "pending"] | None = None,
                        origin: Literal["explicit", "inferred", "manual"] | None = None,
                        sensitive: bool | None = None, limit: int = Query(100, ge=1, le=1000),
                        offset: int = Query(0, ge=0)) -> dict:
    m = svc(request)
    out = await m.store.list(q=q, kind=kind, status=status, origin=origin, sensitive=sensitive,
                             limit=limit, offset=offset)
    out["counts"] = await m.store.counts()
    out["enabled"] = m.enabled
    return out


@router.post("")
async def add_memory(body: NewMemory, request: Request) -> dict:
    m = svc(request)
    try:
        return await m.add_manual(body.content, body.kind, body.subject, body.sensitive, body.pinned)
    except MemoryRefused as exc:
        raise HTTPException(409 if not m.enabled else 422, str(exc)) from exc


@router.patch("/{memory_id}")
async def edit_memory(memory_id: int, body: MemoryPatch, request: Request) -> dict:
    m = svc(request)
    try:
        if body.status == "active":
            mem = await m.approve(memory_id)
            if body.content is None and body.kind is None and body.subject is None \
                    and body.pinned is None and body.sensitive is None:
                return {"memory": mem, "undo_id": None}
            memory_id = mem["id"]
        fields = body.model_dump(exclude_none=True, exclude={"status"})
        _, after, undo_id = await m.edit(memory_id, "panel", **fields)
        return {"memory": after, "undo_id": undo_id}
    except NotFound as exc:
        raise HTTPException(404, "Memory not found") from exc
    except MemoryRefused as exc:
        raise _refused(exc) from exc


@router.post("/{memory_id}/discard")
async def discard_suggestion(memory_id: int, request: Request) -> dict:
    try:
        undo_id = await svc(request).discard(memory_id)
    except NotFound as exc:
        raise HTTPException(404, "Suggestion not found") from exc
    except MemoryRefused as exc:
        raise _refused(exc) from exc
    return {"discarded": memory_id, "undo_id": undo_id}


@router.get("/{memory_id}/revisions")
async def revisions(memory_id: int, request: Request) -> list[dict]:
    m = svc(request)
    if await m.store.get(memory_id) is None:
        raise HTTPException(404, "Memory not found")
    return await m.store.revisions(memory_id)


@router.post("/{memory_id}/revisions/{revision_id}/revert")
async def revert(memory_id: int, revision_id: int, request: Request) -> dict:
    m = svc(request)
    try:
        before, after = await m.store.revert(memory_id, revision_id)
    except NotFound as exc:
        raise HTTPException(404, "Revision not found") from exc
    except MemoryRefused as exc:
        raise _refused(exc) from exc
    await m.activity.record("memory", "memory reverted", f"#{memory_id}")
    undo_id = m.forget.add_undo("edit", "Reverted", before) if before != after else None
    m.bus.publish({"type": "memory_changed", "op": "updated", "ids": [memory_id]})
    return {"memory": after, "undo_id": undo_id}


@router.delete("/{memory_id}/revisions")
async def delete_history(memory_id: int, request: Request) -> dict:
    # Edit history only (text you may have edited out on purpose); the memory stays.
    m = svc(request)
    if await m.store.get(memory_id) is None:
        raise HTTPException(404, "Memory not found")
    n = await m.store.delete_history(memory_id)
    await m.activity.record("memory", "history deleted", f"#{memory_id}: {n} revision{'s' if n != 1 else ''}")
    return {"deleted_revisions": n}


# ------------------------------------------------------------------ forgetting
@router.post("/forget")
async def forget(body: ForgetBody, request: Request) -> dict:
    m = svc(request)
    if not (body.ids or (body.about and body.about.strip()) or body.all):
        raise HTTPException(422, "Say what to forget: ids, about, or all.")
    req = await m.forget.create(ids=body.ids, about=body.about, everything=body.all, origin="panel")
    if req is None:
        return {"request": None, "message": "Nothing matches, so there is nothing to forget."}
    return {"request": m.forget.public(req)}


@router.post("/forget/{request_id}/confirm")
async def confirm_forget(request_id: str, request: Request, body: ConfirmBody | None = None) -> dict:
    m = svc(request)
    try:
        return await m.forget.confirm(request_id, via="button", typed=body.typed if body else None)
    except ForgetInvalid as exc:
        raise HTTPException(409, {"code": "forget_invalid", "reason": exc.reason, "message": str(exc)}) from exc


@router.post("/forget/{request_id}/cancel")
async def cancel_forget(request_id: str, request: Request) -> dict:
    return {"cancelled": await svc(request).forget.cancel(request_id, "closed")}


@router.post("/undo/{undo_id}")
async def undo(undo_id: str, request: Request) -> dict:
    try:
        return await svc(request).forget.undo(undo_id)
    except ForgetInvalid as exc:
        raise HTTPException(409, {"code": exc.reason, "message": str(exc)}) from exc


# ---------------------------------------------------------------------- export
@router.get("/export")
async def export(request: Request, summaries: bool = True, revisions: bool = False,
                 pending: bool = True) -> Response:
    m = svc(request)
    data = await m.store.export(summaries=summaries, revisions=revisions, pending=pending)
    await m.activity.record("memory", "memory exported",
                            f"{len(data['memories'])} memories" + (", with history" if revisions else ""))
    name = f"jarvis-memory-{datetime.now().strftime('%Y%m%d')}.json"
    return Response(json.dumps(data, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------- summaries
@router.get("/summaries")
async def list_summaries(request: Request) -> list[dict]:
    return await svc(request).store.list_summaries()


@router.patch("/summaries/{conversation_id}")
async def edit_summary(conversation_id: str, body: SummaryPatch, request: Request) -> dict:
    m = svc(request)
    current = await m.store.get_summary(conversation_id)
    if current is None:
        raise HTTPException(404, "Summary not found")
    fields: dict = {}
    if body.excluded is not None:
        fields["excluded"] = body.excluded
    if body.rolling is not None:
        fields["rolling"] = body.rolling
    if body.summary is not None and current.get("digest"):
        digest = {**current["digest"], "summary": body.summary}
        fields["digest"] = digest
        fields["digest_text"] = " ".join([digest.get("title", ""), digest["summary"],
                                          *digest.get("decisions", []), *digest.get("open_threads", [])])
    out = await m.store.save_summary(conversation_id, **fields)
    await m.activity.record("memory", "summary edited", ", ".join(fields) or "no change")
    return out


@router.delete("/summaries/{conversation_id}")
async def delete_summary(conversation_id: str, request: Request) -> dict:
    # A summary is JARVIS's own condensed note of a conversation (the
    # conversation itself is untouched); the panel confirms before calling this.
    m = svc(request)
    snap = await m.store.snapshot([], [conversation_id])
    if not snap["summaries"]:
        raise HTTPException(404, "Summary not found")
    await m.store.delete_snapshot(snap)
    await m.activity.record("memory", "summary deleted", "1 summary (conversation kept)")
    undo_id = m.forget.add_undo("forget", "Summary deleted", snap)
    return {"deleted": conversation_id, "undo_id": undo_id}


class BackfillBody(BaseModel):
    sessions: int = Field(5, ge=1, le=50)
    confirm: bool = False          # false = estimate only; nothing is sent


@router.post("/summaries/backfill")
async def backfill(body: BackfillBody, request: Request) -> dict:
    """The optional "summarise my last N sessions" (section 6.2). Without
    confirm it only returns the estimate; nothing leaves the machine."""
    m = svc(request)
    summariser = request.app.state.summariser
    if body.confirm and not summariser.active:
        raise HTTPException(409, "Turn on memory and session summaries first.")
    if not body.confirm:
        return {"started": False, **await summariser.backfill_estimate(body.sessions)}
    return {"started": True, **await summariser.backfill(body.sessions)}


# -------------------------------------------------------------------- settings
@router.get("/settings")
async def get_prefs(request: Request) -> MemoryPrefs:
    return svc(request).prefs


@router.put("/settings")
async def put_prefs(patch: MemoryPrefsPatch, request: Request) -> MemoryPrefs:
    try:
        return await svc(request).update_prefs(patch)
    except PrefsRefused as exc:
        raise HTTPException(403, str(exc)) from exc


@router.get("/kinds")
async def kinds() -> list[str]:
    return list(KINDS)
