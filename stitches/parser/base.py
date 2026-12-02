"""PDF -> pattern pipeline (skeleton).

Planned pipeline:

    extract_text -> find_rounds -> RuleParser -> validate (Round.is_consistent)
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
from .segment import find_rounds

class Parser(Protocol):
    def parse_round(self, round_id: str, text: str) -> Round | None:
        """Return a Round, or None if this parser can't handle the text."""
        ...


def extract_pages(pdf_bytes: bytes) -> list[str]:
    """Text layer of each page. Scanned PDFs give empty strings (OCR is a TODO)."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return [page.extract_text() or "" for page in pdf.pages]


def extract_text(pdf_bytes: bytes) -> str:
    return "\n".join(extract_pages(pdf_bytes))


def split_rounds(text: str) -> list[tuple[str, str]]:
    """``(round_id, round_text)`` pairs found in pattern text (see segment.py)."""
    rounds, _ = find_rounds(text)
    return [(r.id, r.text) for r in rounds]
