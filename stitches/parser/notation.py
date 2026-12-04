"""Normalized round notation -> list of Steps.

The LLM translates messy pattern prose into this tiny, regular notation and this
module turns it into structured steps deterministically:

    6 sc                      -> six single crochets
    sc, inc                   -> sc then inc
    (sc, inc) x6              -> repeat the group 6 times
    (2 sc, (ch, dc) x2) x4    -> groups nest
    2 dc, ch 2                -> "ch 2" and "2 ch" are the same
    dec x2                    -> two decreases

Loop modifiers go in front of what they apply to, up to the next comma:

    flo 60 sc                 -> 60 single crochets in the front loop only
    flo (4 sc, inc, 4 sc), 18 hdc   -> the group is front-loop, the 18 hdc are not
    sc, blo 2 sc              -> only the last two are back-loop
    sc flo                    -> also accepted: modifier after the stitch name
    flo ((sc, inc) x6)        -> parentheses make it cover several items

Grammar:  seq := item ("," item)*    item := ["flo"|"blo"] (group | stitch)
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

# "N sc together" -> one stitch from N: a normal decrease, or the 3-in-1 decrease
TOGETHER = {2: "dec", 3: "triple-dec"}

_TOKEN = re.compile(r"\s*(?:(\d+)|([(),])|([A-Za-z]+(?:-[A-Za-z]+)*)|([×*]))")


class NotationError(ValueError):
    pass


def _tokenize(text: str) -> list[tuple[str, str]]:
    """Tokens: int, '(' ')' ',', word, and 'x' (the repeat marker)."""
    tokens: list[tuple[str, str]] = []
    pos = 0
    text = re.sub(r"\binc3(?:sc)?\b", "triple-inc", text.strip(), flags=re.I)  # "inc3sc": 3 sc in one stitch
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


LOOP_MODIFIERS = ("flo", "blo")
NO_LOOP = frozenset({"ch", "turn", "fasten off", "skip", "mr"})  # nothing to take a loop of


def _with_loop(step: Step, loop: str) -> Step:
    """Mark every stitch inside ``step`` as worked in the front or back loop only."""
    if isinstance(step, Repeat):
        return Repeat(repeat=step.repeat, do=[_with_loop(s, loop) for s in step.do])
    if step.stitch in NO_LOOP or step.stitch.endswith((" flo", " blo")):
        return step
    return Stitch(stitch=f"{step.stitch} {loop}", count=step.count)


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
        if self.peek() == "word" and self.t[self.i][1] in LOOP_MODIFIERS and self.t[self.i + 1 : self.i + 2]:
            loop = self.take("word")
            return _with_loop(self.item(), loop)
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
        together = None  # how many stitches are worked together, for "3 sc together" / "sc3tog"
        while self.peek() == "word":  # multi-word names: "sl st", "fasten off", "sc blo"
            words.append(self.take("word"))
        if len(words) > 1 and words[0] in LOOP_MODIFIERS:  # "6 flo sc" -> "6 sc flo"
            words = words[1:] + words[:1]
        if words[-1] in ("together", "tog") and len(words) > 1:
            words.pop()
            together = count
        elif words == ["sc"] and self.peek() == "int" and self.t[self.i + 1 : self.i + 2] == [("word", "tog")]:
            together = int(self.take("int"))
            self.take("word")
        if together is not None:
            if words != ["sc"] or together not in TOGETHER:
                raise NotationError(f"only 2 or 3 sc together are supported, not {together} {' '.join(words)}")
            return Stitch(stitch=TOGETHER[together], count=1)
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
