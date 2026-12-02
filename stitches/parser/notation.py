"""Normalized round notation -> list of Steps.

The LLM translates messy pattern prose into this tiny, regular notation and this
module turns it into structured steps deterministically:

    6 sc                      -> six single crochets
    sc, inc                   -> sc then inc
    (sc, inc) x6              -> repeat the group 6 times
    (2 sc, (ch, dc) x2) x4    -> groups nest
    2 dc, ch 2                -> "ch 2" and "2 ch" are the same
    dec x2                    -> two decreases

Grammar:  seq := item ("," item)*    item := group | stitch
          group := "(" seq ")" ["x" INT]    stitch := [INT] NAME [INT] ["x" INT]
"""

from __future__ import annotations

import re

from ..models import KNOWN_ACTIONS, Repeat, Step, Stitch, base_stitch

ALIASES = {
    "slst": "sl st",
    "slip stitch": "sl st",
    "chain": "ch",
    "single crochet": "sc",
    "half double crochet": "hdc",
    "double crochet": "dc",
    "treble crochet": "tr",
    "increase": "inc",
    "decrease": "dec",
}

_TOKEN = re.compile(r"\s*(?:(\d+)|([(),])|([A-Za-z]+(?:-[A-Za-z]+)*)|([×*]))")


class NotationError(ValueError):
    pass


def _tokenize(text: str) -> list[tuple[str, str]]:
    """Tokens: int, '(' ')' ',', word, and 'x' (the repeat marker)."""
    tokens: list[tuple[str, str]] = []
    pos = 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise NotationError(f"unexpected character {text[pos]!r} at {pos} in {text!r}")
        if m.group(1):
            tokens.append(("int", m.group(1)))
        elif m.group(2):
            tokens.append((m.group(2), m.group(2)))
        elif m.group(3):
            word = m.group(3).lower()
            tokens.append(("x", "x") if word == "x" else ("word", word))
        else:
            tokens.append(("x", "x"))
        pos = m.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.t = tokens
        self.i = 0

    def peek(self) -> str | None:
        return self.t[self.i][0] if self.i < len(self.t) else None

    def take(self, kind: str) -> str:
        if self.peek() != kind:
            raise NotationError(f"expected {kind}, found {self.peek()!r}")
        v = self.t[self.i][1]
        self.i += 1
        return v

    def seq(self) -> list[Step]:
        items = [self.item()]
        while self.peek() == ",":
            self.take(",")
            items.append(self.item())
        return items

    def item(self) -> Step:
        if self.peek() == "(":
            self.take("(")
            inner = self.seq()
            self.take(")")
            times = 1
            if self.peek() == "x":
                self.take("x")
                times = int(self.take("int"))
            return Repeat(repeat=times, do=inner)
        count = 1
        if self.peek() == "int":
            count = int(self.take("int"))
        words = [self.take("word")]
        while self.peek() == "word":  # multi-word names: "sl st", "fasten off", "sc blo"
            words.append(self.take("word"))
        name = " ".join(words)
        name = ALIASES.get(name, name)
        if base_stitch(name) not in KNOWN_ACTIONS:
            raise NotationError(f"unknown stitch {name!r}")
        if self.peek() == "int":  # "ch 2"
            count = int(self.take("int"))
        if name == "skip" and self.peek() == "word" and self.t[self.i][1] in ("st", "sts", "stitch", "stitches"):
            self.take("word")  # "skip 7 stitches"
        if self.peek() == "x":  # "dec x2"
            self.take("x")
            count *= int(self.take("int"))
        return Stitch(stitch=name, count=count)


def parse_notation(text: str) -> list[Step]:
    """Parse normalized notation. Raises NotationError on anything malformed."""
    tokens = _tokenize(text)
    if not tokens:
        raise NotationError("empty notation")
    p = _Parser(tokens)
    steps = p.seq()
    if p.i != len(tokens):
        raise NotationError(f"unexpected {tokens[p.i][1]!r} after end of round")
    return steps


def to_notation(steps: list[Step]) -> str:
    """Inverse of parse_notation, for showing steps in an editable field."""
    parts = []
    for step in steps:
        if isinstance(step, Stitch):
            parts.append(f"{step.count} {step.stitch}" if step.count > 1 else step.stitch)
        else:
            inner = to_notation(step.do)
            parts.append(f"({inner}) x{step.repeat}" if step.repeat > 1 else f"({inner})")
    return ", ".join(parts)
