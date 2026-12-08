"""What JARVIS says aloud when a spoken request opens a deletion card.

Counts only (plus a subject you named yourself): the memories are never read
out. The prompt asks no question, because nothing you say can answer it. A
deletion is approved only by the on-screen Confirm button (for "forget
everything", by also typing FORGET into the card). Spoken confirmation of
deletions was removed: speech recognition is not identity verification, and
another person's voice could be heard as yours.
"""

from __future__ import annotations

import re
from typing import Any

SCREEN_ONLY = "Nothing is deleted unless you press Forget on the screen."


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _spoken_subject(subject: str | None) -> str | None:
    if not subject:
        return None
    s = " ".join(subject.split())
    if len(s) > 40 or not re.fullmatch(r"[\w' \-]+", s):
        return None
    return s


def prompt_text(public: dict[str, Any], subject_named: str | None) -> str:
    """The fixed spoken line for a card: counts, where to look, how to confirm."""
    n_mem = len(public["memories"])
    n_pending = len(public["pending"])
    n_sum = len(public["summaries"])
    subject = None if public.get("everything") else _spoken_subject(subject_named)
    parts = []
    if n_mem:
        parts.append(_plural(n_mem, "memory", "memories"))
    if n_pending:
        parts.append(_plural(n_pending, "suggestion", "suggestions"))
    if n_sum:
        parts.append(_plural(n_sum, "summary", "summaries"))
    if not parts:
        parts.append("nothing")
    head = parts[0] + (f" about {subject}" if subject else "")
    rest = parts[1:]
    found = head if not rest else head + ", " + (" and ".join(rest) if len(rest) == 1
                                                 else ", ".join(rest[:-1]) + " and " + rest[-1])
    single = n_mem + n_pending + n_sum == 1
    where = "It's shown on your screen." if single else "The full list is on your screen."
    return f"I found {found}. {where} {SCREEN_ONLY}"
