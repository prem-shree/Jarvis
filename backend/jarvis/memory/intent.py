"""Detects the user's own remember / correct / forget intent (section 4.2).

The Gatekeeper trusts these flags, not Claude's claims: Claude can say a user
asked to remember something, but only text the user wrote (or said) counts.

Pasted text is not the user speaking: intents count only in the user's own
sentences (a message under 600 characters, or the first or last sentence of
a longer one) and never inside quoted or fenced text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

OWN_TEXT_LIMIT = 600

_FENCE = re.compile(r"```.*?(```|$)", re.DOTALL)
_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|«[^»]*»")
_QUOTE_LINE = re.compile(r"^\s*>.*$", re.MULTILINE)
_SENTENCES = re.compile(r"[^.!?\n]+[.!?]*")

_NEG_REMEMBER = re.compile(
    r"\b(?:don'?t|do\s+not|dont|no\s+need\s+to|never|please\s+don'?t|you\s+don'?t\s+need\s+to)\s+"
    r"(?:remember|save|note|keep|store|record)\b|\bnever\s*mind\b", re.IGNORECASE)
_FORGET_NEGATED_REMEMBER = re.compile(
    r"\b(?:don'?t|do\s+not|dont)\s+remember\s+(?:this|that|it)\b|\bstop\s+remembering\b", re.IGNORECASE)
_DONT_FORGET = re.compile(r"\b(?:don'?t|do\s+not|dont|never)\s+forget\b", re.IGNORECASE)
_NEG_FORGET = re.compile(r"\b(?:don'?t|do\s+not|dont|never|no\s+need\s+to)\s+(?:delete|remove|erase)\b",
                         re.IGNORECASE)
_QUESTION_REMEMBER = re.compile(
    r"\b(?:do|did|can|could|would|will)\s+you\s+(?:still\s+)?remember\b|\bwhat\s+(?:do|did)\s+you\s+remember\b"
    r"|\bremember\s+when\b|\bif\s+you\s+remember\b", re.IGNORECASE)

_REMEMBER = re.compile(
    r"\b(?:remember|make\s+a\s+note|note\s+(?:that|this|down)|keep\s+in\s+mind|save\s+(?:that|this|it)"
    r"|take\s+a\s+note|memori[sz]e)\b", re.IGNORECASE)
_CORRECT = re.compile(
    r"\b(?:actually|no\s+longer|changed|not\s+any\s*more|update|correct\s+that|that'?s\s+(?:wrong|outdated)"
    r"|instead)\b", re.IGNORECASE)
_FORGET = re.compile(r"\b(?:forget|delete|remove|erase|stop\s+remembering|wipe)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Intent:
    remember: bool = False
    correct: bool = False
    forget: bool = False
    no_save: bool = False      # "don't remember / don't save this": nothing may be stored

    def as_dict(self) -> dict[str, bool]:
        return {"remember": self.remember, "correct": self.correct, "forget": self.forget,
                "no_save": self.no_save}


def own_text(message: str) -> str:
    """The part of a message that is the user's own words."""
    text = _FENCE.sub(" ", message)
    text = _QUOTE_LINE.sub(" ", text)
    text = _QUOTED.sub(" ", text)
    if len(message) < OWN_TEXT_LIMIT:
        return text
    sentences = [s.strip() for s in _SENTENCES.findall(text) if s.strip()]
    if not sentences:
        return ""
    return sentences[0] if len(sentences) == 1 else f"{sentences[0]} {sentences[-1]}"


def detect(message: str) -> Intent:
    text = own_text(message or "")
    if not text.strip():
        return Intent()
    forget = False
    remember = False
    # "Don't remember this" / "stop remembering": a forget request, never a save.
    if _FORGET_NEGATED_REMEMBER.search(text):
        forget = True
    no_save = bool(_NEG_REMEMBER.search(text)) and not bool(re.search(r"\bnever\s*mind\b", text, re.I)) \
        or bool(_FORGET_NEGATED_REMEMBER.search(text))
    stripped = _NEG_REMEMBER.sub(" ", text)
    # "Don't forget ..." is a remember-intent, not a forget.
    dont_forget = bool(_DONT_FORGET.search(stripped))
    if dont_forget:
        remember = True
        stripped = _DONT_FORGET.sub(" ", stripped)
    stripped_q = _QUESTION_REMEMBER.sub(" ", stripped)
    if _REMEMBER.search(stripped_q):
        remember = True
    no_forget = _NEG_FORGET.sub(" ", stripped)
    if _FORGET.search(no_forget):
        forget = True
    if no_save:
        remember = False
    return Intent(remember=remember, correct=bool(_CORRECT.search(stripped)), forget=forget, no_save=no_save)


def names_subject(message: str, subject: str | None) -> bool:
    """Did the user's own words name this subject (case-insensitive, word match)?"""
    if not subject or not subject.strip():
        return False
    text = own_text(message).lower()
    words = [w for w in re.findall(r"[\w']+", subject.lower()) if len(w) >= 3]
    return any(re.search(rf"\b{re.escape(w)}", text) for w in words)
