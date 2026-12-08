"""REST endpoints: health, conversation history and the activity log."""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Query, Request

from jarvis import __version__

router = APIRouter(prefix="/api")


@router.get("/health")
async def health(request: Request) -> dict:
    s = request.app.state.settings
    return {
        "status": "online",
        "version": __version__,
        "assistant": s.assistant_name,
        "model": s.model,
        "effort": s.effort,
        "llm_key_configured": s.llm_configured,
        "uptime_s": round(time.monotonic() - request.app.state.started_at),
    }


@router.get("/conversations")
async def list_conversations(request: Request, limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    return await request.app.state.db.list_conversations(limit)


@router.get("/conversations/{conversation_id}/messages")
async def get_messages(conversation_id: str, request: Request) -> list[dict]:
    db = request.app.state.db
    if await db.get_conversation(conversation_id) is None:
        raise HTTPException(404, "Conversation not found")
    return await db.get_messages(conversation_id)


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str, request: Request) -> dict:
    # The UI asks the user to confirm before calling this.
    state = request.app.state
    conv = await state.db.get_conversation(conversation_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    await state.db.delete_conversation(conversation_id)
    # Section 4.5f: deleting the session closes its open confirmation cards.
    await state.memory.forget.cancel_where(lambda r: r.conversation_id == conversation_id, "session_deleted")
    await state.activity.record("conversation", "deleted", conv["title"])
    return {"deleted": conversation_id}


@router.get("/activity")
async def activity(request: Request, limit: int = Query(100, ge=1, le=1000)) -> list[dict]:
    return await request.app.state.db.recent_activity(limit)
