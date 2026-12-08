"""Memory settings, stored as the ``memory_prefs`` key in the settings table.

Defaults matter here: after the upgrade nothing is stored under this key, so
memory is OFF (D7).

Spoken confirmation of deletions was removed (revision 5): there is no setting
for it. A ``voice_confirm_deletions`` value stored by an earlier version is
ignored when loading and dropped at the next save; sending it is refused.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

SETTINGS_KEY = "memory_prefs"
REMOVED_KEYS = ("voice_confirm_deletions",)


class MemoryPrefs(BaseModel):
    enabled: bool = False                 # master switch (D7, D12)
    intro_seen: bool = False              # the one-time explanation was shown
    propose_inferred: bool = True         # JARVIS may *propose* memories (always pending)
    session_summaries: bool = True        # rolling summaries and digests, while memory is on
    context_budget_tokens: int = Field(800, ge=100, le=4000)
    pending_days: int = Field(30, ge=0, le=3650)     # 0 = proposals never lapse
    digest_idle_minutes: int = Field(30, ge=5, le=1440)


class MemoryPrefsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")    # an unknown or removed setting is an error, not ignored

    enabled: bool | None = None
    intro_seen: bool | None = None
    propose_inferred: bool | None = None
    session_summaries: bool | None = None
    context_budget_tokens: int | None = Field(None, ge=100, le=4000)
    pending_days: int | None = Field(None, ge=0, le=3650)
    digest_idle_minutes: int | None = Field(None, ge=5, le=1440)
