"""Every finding must point at real text: the quote is looked up in the document itself.

A finding whose quotes cannot be found verbatim (after normalising whitespace, markdown marks,
quotes, dashes, ё and case) is dropped and counted. This is what keeps the report free of
"general phrases": each defect is tied to a line of the document, or it is not reported.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .reader import Document

_TRANS = str.maketrans({"«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "’": "'", "‘": "'",
                        "—": "-", "–": "-", "‐": "-", "−": "-", "ё": "е", "Ё": "Е", " ": " ",
                        "₸": "₸"})


def norm(s: str) -> str:
    s = s.translate(_TRANS)
    s = re.sub(r"\*\*|`|\|", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip().strip(".").lower()


@dataclass
class Located:
    quote: str      # the quote as given
    line: int       # 1-based line in the document
    ok: bool


class Guard:
    def __init__(self, doc: Document):
        self.doc = doc
        self.norm_lines = [norm(ln) for ln in doc.lines]
        # whole text, plus a map from char offset to line number, for quotes that span lines
        self.full = ""
        self.offsets: list[int] = []
        for i, ln in enumerate(self.norm_lines):
            if not ln:
                continue
            start = len(self.full)
            self.full += ln + " "
            self.offsets.append((start, i + 1))  # type: ignore[arg-type]

    def _line_at(self, pos: int) -> int:
        line = 1
        for start, ln in self.offsets:  # type: ignore[misc]
            if start > pos:
                break
            line = ln
        return line

    def locate(self, quote: str) -> Located:
        q = norm(quote or "")
        if len(q) < 4:
            return Located(quote, 0, False)
        # a quote may span list items or lines ("1. ... \n 2. ..."): every piece must be in the text
        pieces = re.split(r"\s*(?:\.\.\.|…)\s*|\n+", (quote or "").translate(_TRANS))
        parts = []
        for piece in pieces:
            piece = norm(re.sub(r"^\s*(?:\d+[.)]|[*•\-])\s+", "", piece))
            if len(piece) >= 4:
                parts.append(piece)
        if not parts:
            return Located(quote, 0, False)
        first_pos = -1
        for p in parts:
            pos = self.full.find(p)
            if pos < 0:
                return Located(quote, 0, False)
            if first_pos < 0:
                first_pos = pos
        return Located(quote, self._line_at(first_pos), True)
