"""REST endpoints for the voice subsystem: status, voices and settings."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request

from jarvis.voice.prefs import VoicePrefs, VoicePrefsPatch

router = APIRouter(prefix="/api/voice")


@router.get("/status")
async def voice_status(request: Request) -> dict:
    voice = request.app.state.voice
    status = await asyncio.to_thread(voice.status)
    status["retain_audio"] = voice.prefs.retain_audio
    return status


@router.get("/voices")
async def voices(request: Request) -> list[dict]:
    return await asyncio.to_thread(request.app.state.voice.tts.list_voices)


@router.get("/settings")
async def get_settings(request: Request) -> VoicePrefs:
    return request.app.state.voice.prefs


@router.put("/settings")
async def put_settings(patch: VoicePrefsPatch, request: Request) -> VoicePrefs:
    state = request.app.state
    before = state.voice.prefs
    try:
        prefs = await state.voice.update_prefs(state.db, patch)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    changed = [k for k, v in prefs.model_dump().items() if getattr(before, k) != v]
    if changed:
        detail = ", ".join(changed)
        if "retain_audio" in changed:
            detail += f" (audio retention {'ENABLED' if prefs.retain_audio else 'disabled'})"
        if "activation" in changed:
            detail += (" (wake word on)" if prefs.activation == "wake_word"
                       else " (wake word off: mic button only)")
        if "wake_autostart" in changed:
            detail += f" (listen for wake word on start {'ENABLED' if prefs.wake_autostart else 'disabled'})"
        await state.activity.record("settings", "voice settings updated", detail)
        state.bus.publish({"type": "voice_settings", "settings": prefs.model_dump()})
    return prefs
