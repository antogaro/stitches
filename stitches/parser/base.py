"""PDF -> pattern pipeline (skeleton).

Planned pipeline:

    extract_text -> split_rounds -> RuleParser -> validate (Round.is_consistent)
                                        | failed
                                        v
                                   LLMParser -> validate -> retry -> needs_review

Only the first two stages are implemented. ``RuleParser`` and ``LLMParser``
should both satisfy the ``Parser`` protocol so they can be chained.
"""

from __future__ import annotations

import io
import re
from typing import Protocol

from ..models import Round

# "Rnd 3:", "Round 3.", "R3 -", "Row 12:" at the start of a line.
ROUND_RE = re.compile(r"^\s*(?:rounds?|rnds?|rows?|r)\s*(\d+(?:\s*[-–]\s*\d+)?)\s*[:.\-–]?\s*", re.I | re.M)


class Parser(Protocol):
    def parse_round(self, round_id: str, text: str) -> Round | None:
        """Return a Round, or None if this parser can't handle the text."""
        ...


def extract_text(pdf_bytes: bytes) -> str:
    """Text layer of a PDF. Scanned PDFs return "" (OCR is a TODO)."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def split_rounds(text: str) -> list[tuple[str, str]]:
    """Split pattern text into ``(round_id, round_text)`` pairs."""
    matches = list(ROUND_RE.finditer(text))
    rounds: list[tuple[str, str]] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = " ".join(text[m.end():end].split())
        rounds.append((re.sub(r"\s+", "", m.group(1)), body))
    return rounds
