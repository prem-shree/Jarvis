"""SecretFilter: keeps credentials out of memory and summaries.

Runs on every memory write (tool calls, panel edits, manual additions,
reverts, proposals) and on every summary. Writes that contain a credential are
refused; summaries have the value replaced by ``[credential removed]``.
This doesn't depend on any model: it is the backstop behind the persona and
the summary prompt, which also say never to keep credentials.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

REFUSAL = ("I won't store passwords, keys or other credentials. "
           "A password manager is the right place for those.")
REDACTED = "[credential removed]"

_KEY_FORMATS = [
    ("anthropic_key", r"\bsk-ant-[A-Za-z0-9_\-]{10,}"),
    ("api_key", r"\bsk-[A-Za-z0-9_\-]{20,}"),
    ("aws_key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("github_token", r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
    ("slack_token", r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    ("google_key", r"\bAIza[0-9A-Za-z_\-]{30,}"),
    ("jwt", r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    ("private_key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
_KEY_RES = [(name, re.compile(rx)) for name, rx in _KEY_FORMATS]

# "<credential word> [up to 3 words] is|was|:|= <value>"
_STRONG = r"passwords?|passcodes?|passphrases?|pin(?:\s+(?:code|number))?|security\s+answers?|recovery\s+codes?|backup\s+codes?|(?:2fa|mfa|otp|one[\s-]time)\s+(?:codes?|passwords?)"
_WEAK = r"secrets?|api[\s_-]?keys?|access\s+keys?|tokens?|logins?|credentials?|private\s+keys?"
_PHRASE = re.compile(
    rf"\b(?P<word>{_STRONG}|{_WEAK})\b(?P<gap>(?:\s+[\w'’]+){{0,3}}?)\s*(?:\bis\b|\bwas\b|\bare\b|:|=|\bset\s+to\b)\s*"
    r"(?P<value>[\"'“‘]?[^\s\"'”’,;]+)",
    re.IGNORECASE,
)
# Values that describe a credential rather than being one.
_NOT_A_VALUE = {
    "a", "an", "the", "my", "your", "his", "her", "their", "our", "in", "on", "at", "stored", "saved",
    "kept", "set", "changed", "expired", "expiring", "required", "needed", "strong", "weak", "long",
    "short", "too", "very", "not", "no", "being", "managed", "reset", "written", "fine", "ok", "okay",
    "safe", "secure", "complicated", "complex", "simple", "easy", "hard", "different", "same", "new",
    "old", "wrong", "correct", "valid", "invalid", "missing", "lost", "forgotten", "case-sensitive",
    "to", "that", "this", "it", "also", "still", "always", "never", "usually", "sometimes",
}
_STRONG_RE = re.compile(rf"^(?:{_STRONG})$", re.IGNORECASE)

_CARD = re.compile(r"(?<!\d)(?:\d[ \-]?){12,18}\d(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){11,30}\b")
_SORT_CODE = re.compile(r"\b\d{2}-\d{2}-\d{2}\b")
_ACCOUNT = re.compile(r"(?<![\d-])\d{8}(?![\d-])")
_TOKEN = re.compile(r"\S{20,}")
_QUALIFIER = re.compile(r"^\s+(?:for|to|of|on|at|with)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Finding:
    kind: str
    start: int
    end: int


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _iban_ok(raw: str) -> bool:
    s = raw.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    num = "".join(str(int(c, 36)) for c in moved)
    return int(num) % 97 == 1


def _entropy(s: str) -> float:
    counts = {c: s.count(c) for c in set(s)}
    return -sum(n / len(s) * math.log2(n / len(s)) for n in counts.values())


def _looks_secret(value: str) -> bool:
    has_digit = any(c.isdigit() for c in value)
    has_symbol = any(not c.isalnum() for c in value)
    mixed = any(c.islower() for c in value) and any(c.isupper() for c in value[1:])
    return len(value) >= 4 and (has_digit or has_symbol or mixed) or len(value) >= 16


def _high_entropy(token: str) -> bool:
    classes = sum([any(c.islower() for c in token), any(c.isupper() for c in token),
                   any(c.isdigit() for c in token), any(not c.isalnum() for c in token)])
    if classes < 3 or not any(c.isdigit() for c in token) or "/" in token and token.count("/") > 2:
        return False
    if re.fullmatch(r"[\d\-/.:]+", token) or "." in token and token.count(".") >= 2 and token.replace(".", "").isalpha():
        return False
    return _entropy(token) >= 3.5


def find(text: str) -> list[Finding]:
    """Every credential-like span in ``text``."""
    found: list[Finding] = []
    for name, rx in _KEY_RES:
        found += [Finding(name, m.start(), m.end()) for m in rx.finditer(text)]
    for m in _PHRASE.finditer(text):
        value = m.group("value").strip("\"'“”‘’.!?")
        if not value or value.lower() in _NOT_A_VALUE:
            continue
        strong = bool(_STRONG_RE.match(re.sub(r"\s+", " ", m.group("word").strip())))
        gap = m.group("gap")
        # "password is X", "password for the bank is X": X is the password.
        # "password policy is strict": a description, unless X looks like a secret.
        direct = strong and (not gap.strip() or _QUALIFIER.match(gap))
        if direct or _looks_secret(value):
            found.append(Finding("credential", m.start("value"), m.end("value")))
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and _luhn(digits) and len(set(digits)) > 1:
            found.append(Finding("card_number", m.start(), m.end()))
    for m in _IBAN.finditer(text):
        if _iban_ok(m.group()):
            found.append(Finding("iban", m.start(), m.end()))
    sort = _SORT_CODE.search(text)
    acct = _ACCOUNT.search(text)
    if sort and acct:
        found += [Finding("bank_account", sort.start(), sort.end()), Finding("bank_account", acct.start(), acct.end())]
    for m in _TOKEN.finditer(text):
        if m.group().lower().startswith(("http://", "https://", "www.")):
            continue
        if _high_entropy(m.group().strip(".,;:!?)(\"'")) and not any(f.start <= m.start() < f.end for f in found):
            found.append(Finding("high_entropy", m.start(), m.end()))
    return sorted(found, key=lambda f: (f.start, f.end))


def check(text: str) -> str | None:
    """None if ``text`` may be stored; otherwise the reason it can't."""
    return REFUSAL if find(text) else None


def redact(text: str) -> str:
    """``text`` with every credential-like span replaced by REDACTED."""
    spans = find(text)
    if not spans:
        return text
    out, pos = [], 0
    for f in spans:
        if f.start < pos:          # overlaps the previous finding: extend it
            pos = max(pos, f.end)
            continue
        out.append(text[pos:f.start])
        out.append(REDACTED)
        pos = f.end
    out.append(text[pos:])
    return "".join(out)
