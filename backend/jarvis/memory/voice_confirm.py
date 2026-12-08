"""Answering a deletion card by voice or by typing (section 4.5 of the design).

Deterministic backend code, separate from Claude. Claude never sees or decides
any of this: a spoken or typed answer to an open confirmation card is
classified here, every safeguard is checked here, and only then does the
ForgetManager delete anything. Any doubt means "use the button".

Spoken confirmation is OFF by default. Speech recognition is not identity
verification, and nothing here claims to recognise who is speaking.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------- limits
WINDOW_S = 30.0                 # the single answer window, from the end of the prompt
ECHO_TAIL_S = 1.0               # JARVIS's voice may still be echoing (the playback guard)
QUIET_BEFORE_S = 2.0            # the room must be quiet before the answer
MAX_ANSWER_S = 2.5
MAX_WORDS = 5
MIN_AVG_LOGPROB = -0.4
MAX_NO_SPEECH = 0.3
SECOND_DECODE_TEMPERATURE = 0.2
LOUDNESS_MISMATCH_DB = 12.0     # coarse; not speaker identification
PITCH_MISMATCH_RATIO = 1.6      # coarse; not speaker identification
MIN_PITCH_AGREEMENT = 0.8       # share of voiced frames within PITCH_MISMATCH_RATIO of the request
# Why per frame as well as the median: when another voice overlaps yours
# (you say "No", someone else says "Yes"), Whisper may hear only their "Yes",
# and the median of the mixture can land between the two voices, close
# enough to pass. Frame by frame, the other voice's frames stand out.
PRIOR_SPEECH_FRAMES = 3         # ~100 ms of speech-like sound while JARVIS was silent
MIN_QUIET_COVERAGE = 0.9        # how much of the quiet period the VAD must have seen
MIXED_MAX_WORDS = 8

# ------------------------------------------------------- what counts as what
ACCEPTED = frozenset({
    "yes", "yes please", "yes delete them", "yes delete it", "yes forget them", "yes forget it",
    "confirm", "confirmed", "delete them", "forget them",
})
PLAIN_CANCEL = frozenset({"no", "nope", "cancel", "stop", "don't", "keep them", "never mind"})
CANCEL_WORDS = frozenset({"no", "nope", "not", "don't", "cancel", "stop", "keep", "never", "wait"})
CANCEL_PHRASES = ("do not", "hold on", "never mind")
HEDGES = frozenset({"maybe", "think", "guess", "probably", "sort", "kind", "perhaps", "suppose", "but",
                    "except", "apart", "unless", "if", "actually", "hmm", "um", "uh", "er", "erm",
                    "hm", "mm", "only", "just", "first", "some"})
YES_LIKE = frozenset({"yes", "yeah", "yep", "yup", "yea", "ya", "sure", "ok", "okay", "confirm", "confirmed",
                      "affirmative", "absolutely", "definitely", "correct", "right", "fine", "go"})
ACTION_WORDS = frozenset({"delete", "forget", "remove", "erase", "them", "it", "all", "please"})

_APOS = str.maketrans({"’": "'", "‘": "'", "`": "'"})


def normalize(text: str) -> str:
    """Lower case, no punctuation (apostrophes kept), single spaces."""
    t = (text or "").translate(_APOS).lower()
    t = re.sub(r"\bdont\b", "don't", t)
    t = re.sub(r"[^\w\s']", " ", t)
    t = re.sub(r"(?<!\w)'|'(?!\w)", " ", t)
    return " ".join(t.split())


def _has_cancel(n: str) -> bool:
    words = set(n.split())
    return bool(words & CANCEL_WORDS) or any(re.search(rf"\b{p}\b", n) for p in CANCEL_PHRASES)


def classify(text: str) -> str:
    """approve | cancel | mixed | other | empty, for the WHOLE utterance.

    The cancel check runs first: any negative or cancel word rules approval
    out, whatever else was said. Approval needs the whole utterance to EQUAL
    an accepted form, so "don't delete them" can never match "delete them".
    """
    n = normalize(text)
    words = n.split()
    if not words:
        return "empty"
    if _has_cancel(n):
        if n in PLAIN_CANCEL:
            return "cancel"
        if len(words) <= MIXED_MAX_WORDS or set(words) & YES_LIKE:
            return "mixed"
        return "other"                  # a long new request that happens to contain "no"/"not"
    if n in ACCEPTED and len(words) <= MAX_WORDS:
        return "approve"
    w = set(words)
    if len(words) <= MAX_WORDS and w & (YES_LIKE | HEDGES | ACTION_WORDS):
        return "mixed"
    if w & YES_LIKE and len(words) <= MIXED_MAX_WORDS:
        return "mixed"
    return "other"


# --------------------------------------------------------------- templates
# Fixed wording, filled only with counts (and a subject the user named).
# None of these may claim to recognise or verify the speaker (tested).
BUTTON_TEXT = "Please use the Confirm or Cancel button on screen."
UNCERTAIN_TEXT = "I couldn't confirm that by voice. " + BUTTON_TEXT
HIDDEN_TEXT = "Please use the Confirm button on screen."
CANCELLED_TEXT = "Cancelled. Nothing was deleted."
CHANGED_TEXT = "The list changed. Please review it on screen and use the button."
LISTENING_HINT = "Listening for yes or no · not identity verification · the buttons are most reliable"
ENABLE_DIALOG = (
    "Spoken confirmation lets you answer \"yes\" or \"no\" when JARVIS asks to delete memories. "
    "It is not identity verification. Speech recognition can't establish who is speaking. Someone else "
    "in the room, or audio from a TV or call, could in rare cases be heard as your answer. "
    "JARVIS accepts only a short, clear answer, straight after its question, with the list visible. "
    "If anything is uncertain, it asks you to use the button instead. "
    "The on-screen Confirm button is always the most reliable way to approve a deletion.")
FORBIDDEN_CLAIMS = ("verified", "verify you", "recognised your voice", "recognized your voice", "it's you",
                    "it is you", "identity confirmed", "voice matched", "authenticated", "voiceprint")


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _spoken_subject(subject: str | None) -> str | None:
    if not subject:
        return None
    s = " ".join(subject.split())
    if len(s) > 40 or not re.fullmatch(r"[\w' \-]+", s):
        return None
    n = normalize(s)
    # The prompt must contain none of the accepted answers or cancel words,
    # so JARVIS's own voice heard back can never answer its own question.
    if any(re.search(rf"\b{re.escape(a)}\b", n) for a in ACCEPTED) or _has_cancel(n):
        return None
    return s


def prompt_text(public: dict[str, Any], subject_named: str | None, voice_enabled: bool) -> str:
    """What JARVIS says when a turn opens a confirmation card: counts only."""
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
    ask = ("Should I remove it?" if single else "Should I remove them?") if voice_enabled else BUTTON_TEXT
    return f"I found {found}. {where} {ask}"


def done_text(count: int) -> str:
    return f"Done. {_plural(count, 'memory', 'memories')} deleted. You can undo on screen for 10 seconds."


# ---------------------------------------------------------------- evidence
@dataclass
class Decode:
    text: str
    segments: list[dict[str, float]] = field(default_factory=list)

    @property
    def kind(self) -> str:
        return classify(self.text)


@dataclass
class Evidence:
    """Signal facts about the answer utterance, from the voice pipeline."""
    duration_s: float
    speech_runs: int
    overlapped_playback: bool       # any part during JARVIS's audio or its echo tail
    started_s_after_prompt: float   # from the end of the prompt to the start of the answer
    prior_speech_frames: int        # speech-like frames in the 2 s before, while JARVIS was silent
    prior_coverage: float           # share of those 2 s the VAD actually saw
    loudness_db: float | None = None
    pitch_hz: float | None = None
    pitch_frames: tuple[float, ...] = ()   # f0 of each voiced frame; empty = not measured


@dataclass
class Reference:
    """The spoken request that opened the deletion (for the coarse consistency check)."""
    loudness_db: float | None
    pitch_hz: float | None


@dataclass
class Verdict:
    action: str                     # approve | cancel | button | other
    reason: str
    confidence: float | None = None


def _confidence(*decodes: Decode) -> float | None:
    lps = [s["avg_logprob"] for d in decodes for s in d.segments]
    return round(math.exp(min(lps)), 2) if lps else None


def assess(first: Decode, second: Decode | None, ev: Evidence, ref: Reference | None) -> Verdict:
    """Decide what a spoken answer means. Every rule must pass for approval."""
    k1 = first.kind
    k2 = second.kind if second is not None else None
    if k1 == "other":
        return Verdict("other", "different_request")
    if k1 == "empty":
        return Verdict("button", "unclear")
    if k1 == "cancel" or k2 == "cancel":
        if k1 == "cancel" and k2 in (None, "cancel", "empty", "mixed", "other"):
            # Cancelling is the safe direction: a clear transcript is enough.
            clear = all(s["no_speech_prob"] <= 0.6 and s["avg_logprob"] >= -1.0 for s in first.segments)
            if clear and not ev.overlapped_playback:
                return Verdict("cancel", "cancel", _confidence(first))
        return Verdict("button", "decodes_disagree" if k1 != k2 else "unclear")
    if k1 != "approve":
        return Verdict("button", "mixed" if _has_cancel(normalize(first.text)) else "ambiguous")
    # ---- approval: every check, in order; the first failure decides.
    if second is None or k2 != "approve" or normalize(second.text) != normalize(first.text):
        return Verdict("button", "decodes_disagree")
    for s in first.segments + second.segments:
        if s["avg_logprob"] < MIN_AVG_LOGPROB:
            return Verdict("button", "low_confidence")
        if s["no_speech_prob"] > MAX_NO_SPEECH:
            return Verdict("button", "no_speech")
    if not first.segments:
        return Verdict("button", "low_confidence")
    if ev.overlapped_playback or ev.started_s_after_prompt < ECHO_TAIL_S:
        return Verdict("button", "overlap_playback")
    if ev.started_s_after_prompt > WINDOW_S:
        return Verdict("button", "window_expired")
    if ev.duration_s > MAX_ANSWER_S:
        return Verdict("button", "too_long")
    if ev.speech_runs != 1:
        return Verdict("button", "multiple_segments")
    if ev.prior_coverage < MIN_QUIET_COVERAGE or ev.prior_speech_frames >= PRIOR_SPEECH_FRAMES:
        return Verdict("button", "speech_before_answer")
    if ref is None or ref.loudness_db is None or ev.loudness_db is None:
        return Verdict("button", "no_reference")
    if abs(ev.loudness_db - ref.loudness_db) > LOUDNESS_MISMATCH_DB:
        return Verdict("button", "loudness_mismatch")
    if ref.pitch_hz is None or ev.pitch_hz is None:
        return Verdict("button", "no_pitch")
    ratio = max(ev.pitch_hz, ref.pitch_hz) / min(ev.pitch_hz, ref.pitch_hz)
    if ratio > PITCH_MISMATCH_RATIO:
        return Verdict("button", "pitch_mismatch")
    if not ev.pitch_frames:
        return Verdict("button", "no_pitch")
    agree = sum(1 for f in ev.pitch_frames
                if max(f, ref.pitch_hz) / min(f, ref.pitch_hz) <= PITCH_MISMATCH_RATIO)
    if agree / len(ev.pitch_frames) < MIN_PITCH_AGREEMENT:
        return Verdict("button", "pitch_inconsistent")
    return Verdict("approve", "accepted", _confidence(first, second))


# ------------------------------------------------------------ the windows
@dataclass
class AnswerWindow:
    """The single chance to answer one card, by voice or by typing.

    States: pending (prompt still playing) -> open -> answering -> closed.
    Once closed it never reopens; each request gets at most one of each kind.
    """
    request_id: str
    session_id: str
    kind: str                               # voice | typed
    conversation_id: str | None = None
    prompt_speech_id: int | None = None
    reference: Reference | None = None
    state: str = "pending"
    reason: str | None = None
    opened_at: float | None = None          # monotonic time
    opened_clock: int | None = None         # microphone audio clock, in samples
    answer_utterance: int | None = None
    on_close: Callable[[AnswerWindow], None] | None = None

    @property
    def closed(self) -> bool:
        return self.state == "closed"

    def open(self, now: float, clock: int | None = None) -> None:
        if self.state == "pending":
            self.state = "open"
            self.opened_at = now
            self.opened_clock = clock

    def close(self, reason: str) -> None:
        if self.state == "closed":
            return
        self.state = "closed"
        self.reason = reason
        if self.on_close is not None:
            self.on_close(self)
