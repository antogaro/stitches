"""Deterministic page segmentation: find rounds, their ids, printed totals and
section headings. Interpreting the stitch instructions is left to the LLM.

Recognised round starts ("1.- ", "R3: ", "Rnd 7. ", "Rounds 3-4: ", "12) "):
a number (or range) followed by punctuation and whitespace, optionally preceded by
Rnd/Round/Row/R. A round continues over following lines until a line ends in a
printed total like "(18)" or "[10]" (max 4 lines), so wrapped rounds are kept whole.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ROUND_START = re.compile(
    r"^\s*(?:rounds?|rnds?|rows?|r)?\s*(\d+(?:\s*[-–]\s*(?:r\s*)?\d+)?)\s*(?:\.-|[.:)\-–])\s+(.*)$", re.I
)
# a stitch word must appear, so "2. Use a 2.0 mm hook" list items don't count
STITCH_WORD = re.compile(r"\b(?:sc|hdc|dc|tr|inc|dec|ch|sl\s?st|slst|sts?|stitch(?:es)?)\b", re.I)
TOTAL = re.compile(r"[(\[]\s*(\d+)\s*(?:sts?|stitch(?:es)?)?\s*[)\]]\s*\.?\s*$", re.I)
ROW_COUNT = re.compile(r"\s*\(\s*\d+\s*(?:rows?|rounds?)\s*\)\s*$", re.I)  # "(4 rows)"
MAX_LINES = 4


@dataclass
class RawRound:
    section: str
    id: str  # as printed: "3", "3-6"
    text: str  # instruction text, id prefix removed
    total: int | None
    page: int = 0


def _is_heading(line: str) -> bool:
    s = line.strip()
    words = s.split()
    return (
        0 < len(words) <= 4
        and not any(c.isdigit() for c in s)
        and not s.endswith((".", ",", ":", ";"))
        and s[0].isupper()
    )


def _undouble(word: str) -> str:
    """'NNNooossseee' -> 'Nose', 'TTaabbllee' -> 'Table': some PDFs draw headings twice or
    three times offset, so the text layer repeats every character. Only collapses a word when
    EVERY run of equal characters is a multiple of k, so normal words ('Moogle', 'Cotton') are safe."""
    if len(word) < 4:
        return word
    runs = [(m.group(1), len(m.group(0))) for m in re.finditer(r"(.)\1*", word)]
    for k in (3, 2):
        if all(n % k == 0 for _, n in runs):
            return "".join(ch * (n // k) for ch, n in runs)
    return word


def _clean_heading(line: str) -> str:
    line = re.sub(r"\s*\((?:continued?|cont\.?)\)\s*$", "", line.strip(), flags=re.I)
    return " ".join(_undouble(w) for w in line.split())


def _split_total(text: str) -> tuple[str, int | None]:
    text = ROW_COUNT.sub("", text).strip()
    m = TOTAL.search(text)
    return (text, int(m.group(1))) if m else (text, None)


def find_rounds(text: str, section: str = "", page: int = 0) -> tuple[list[RawRound], str]:
    """Rounds on one page of text, plus the section in force at the end of it
    (pass it back in for the next page so sections can span pages)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    rounds: list[RawRound] = []
    i = 0
    while i < len(lines):
        m = ROUND_START.match(lines[i])
        if m and STITCH_WORD.search(m.group(2)):
            body = m.group(2).strip()
            used = 1
            while TOTAL.search(ROW_COUNT.sub("", body).strip()) is None and used < MAX_LINES and i + used < len(lines):
                if ROUND_START.match(lines[i + used]):
                    break
                body += " " + lines[i + used].strip()
                used += 1
            if TOTAL.search(ROW_COUNT.sub("", body).strip()) is None and used > 1:
                # no total ever appeared: don't trust the extra lines, they're probably prose
                body, used = m.group(2).strip(), 1
            body, total = _split_total(body)
            rounds.append(RawRound(section or "Pattern", re.sub(r"\s+", "", m.group(1)), " ".join(body.split()), total, page))
            i += used
            continue
        if _is_heading(lines[i]):
            section = _clean_heading(lines[i])
        i += 1
    return rounds, section
