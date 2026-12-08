"""Turn streamed markdown replies into speakable sentences.

Replies are written for the screen. Before speaking, code blocks and tables
are replaced by a short spoken pointer, markdown syntax is stripped, and URLs
are not read out character by character. ``SentenceChunker`` works
incrementally so speech can start after the first sentence instead of after
the whole reply.
"""

from __future__ import annotations

import re

_ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "st", "vs", "etc", "e.g", "i.e", "approx", "no", "fig", "jr", "sr"}
_SENTENCE_END = re.compile(r"([.!?…]+)[\"')\]]*\s")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL = re.compile(r"https?://\S+")
_EMPH = re.compile(r"(\*\*|__|\*|_|~~|`)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*")
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
_QUOTE = re.compile(r"^\s*>\s?")


def clean_inline(text: str) -> str:
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("the link on screen", text)
    text = _EMPH.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def clean_line(line: str) -> str:
    line = _HEADING.sub("", line)
    line = _QUOTE.sub("", line)
    line = _BULLET.sub("", line)
    return clean_inline(line)


def speakable(markdown: str) -> str:
    """Whole-text conversion (used for non-streamed text such as errors)."""
    chunker = SentenceChunker()
    parts = chunker.feed(markdown) + chunker.flush()
    return " ".join(parts)


class SentenceChunker:
    """Feed streamed text; get back complete, cleaned sentences."""

    CODE_NOTE = "I've put the code on screen."
    TABLE_NOTE = "The table is on screen."

    def __init__(self) -> None:
        self._buf = ""
        self._in_code = False
        self._in_table = False
        self._noted_code = False
        self._noted_table = False

    def feed(self, text: str) -> list[str]:
        self._buf += text
        out: list[str] = []
        while True:
            if self._in_code:
                end = self._buf.find("```")
                if end < 0:
                    # keep a possible partial fence at the tail
                    self._buf = self._buf[-2:]
                    return out
                nl = self._buf.find("\n", end)
                self._buf = self._buf[nl + 1:] if nl >= 0 else ""
                self._in_code = False
                continue

            line_end = self._buf.find("\n")
            line = self._buf if line_end < 0 else self._buf[:line_end]
            stripped = line.lstrip()

            if stripped.startswith("```"):
                if not self._noted_code:
                    out.append(self.CODE_NOTE)
                    self._noted_code = True
                self._in_code = True
                self._buf = self._buf[line_end + 1:] if line_end >= 0 else ""
                if line_end < 0:
                    return out
                continue
            if stripped.startswith("|"):
                if line_end < 0:
                    return out  # wait for the full row
                if not self._noted_table:
                    out.append(self.TABLE_NOTE)
                    self._noted_table = True
                self._buf = self._buf[line_end + 1:]
                continue
            if line_end < 0 and len(stripped) < 3 and stripped and stripped[0] in "`|#":
                return out  # might become a fence/table/heading; wait

            # Sentence boundary inside the current line?
            m = self._find_sentence_end(line)
            if m is not None:
                sentence, rest = line[:m], line[m:]
                self._buf = rest.lstrip(" \t") + (self._buf[line_end:] if line_end >= 0 else "")
                self._emit(sentence, out)
                continue
            if line_end >= 0:  # a newline ends a fragment (list items, headings)
                self._buf = self._buf[line_end + 1:]
                self._emit(line, out)
                continue
            return out

    def flush(self) -> list[str]:
        out: list[str] = []
        if not self._in_code and self._buf.strip() and not self._buf.lstrip().startswith("|"):
            self._emit(self._buf, out)
        self._buf = ""
        return out

    @staticmethod
    def _find_sentence_end(line: str) -> int | None:
        for m in _SENTENCE_END.finditer(line):
            before = line[: m.start(1)]
            word = before.split()[-1].lower() if before.split() else ""
            if m.group(1) == "." and (word in _ABBREVIATIONS or (len(word) == 1 and word.isalpha())):
                continue
            return m.end()
        return None

    @staticmethod
    def _emit(fragment: str, out: list[str]) -> None:
        cleaned = clean_line(fragment)
        if cleaned and re.search(r"\w", cleaned):
            out.append(cleaned)
