"""Memory settings, stored as the ``memory_prefs`` key in the settings table.

Defaults matter here: after the upgrade nothing is stored under this key, so
memory is OFF and spoken confirmation of deletions is OFF (D7, D14).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

SETTINGS_KEY = "memory_prefs"


class MemoryPrefs(BaseModel):
    enabled: bool = False                 # master switch (D7, D12)
    intro_seen: bool = False              # the one-time explanation was shown
    propose_inferred: bool = True         # JARVIS may *propose* memories (always pending)
    session_summaries: bool = True        # rolling summaries and digests, while memory is on
    context_budget_tokens: int = Field(800, ge=100, le=4000)
    pending_days: int = Field(30, ge=0, le=3650)     # 0 = proposals never lapse
    digest_idle_minutes: int = Field(30, ge=5, le=1440)
    voice_confirm_deletions: bool = False  # optional, off by default (D14)


class MemoryPrefsPatch(BaseModel):
    enabled: bool | None = None
    intro_seen: bool | None = None
    propose_inferred: bool | None = None
    session_summaries: bool | None = None
    context_budget_tokens: int | None = Field(None, ge=100, le=4000)
    pending_days: int | None = Field(None, ge=0, le=3650)
    digest_idle_minutes: int | None = Field(None, ge=5, le=1440)
    voice_confirm_deletions: bool | None = None
    # Turning spoken confirmation ON must come from the explanation dialog,
    # which states it is not identity verification (section 4.5, "Enabling").
    voice_confirm_acknowledged: bool | None = None
