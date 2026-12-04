"""Pattern schema and expansion logic.

A pattern is sections -> rounds -> steps. A step is either a run of one
stitch (``{stitch: sc, count: 6}``) or a repeated group
(``{repeat: 6, do: [...]}``).

Two different numbers matter and must not be confused:

* *actions*: what you tap "next" for. An ``inc`` is one action.
* *stitch count*: how many stitches the round has when finished, i.e. the
  number written in parentheses at the end of a round, e.g. ``(18)``. An
  ``inc`` adds two stitches, a ``dec`` adds one, and chains / slip stitches
  do not count.
"""

from __future__ import annotations

from typing import Union

from pydantic import BaseModel, Field

# How many stitches each action contributes to the round's final count.
STITCHES_PRODUCED: dict[str, int] = {
    "sc": 1,
    "hdc": 1,
    "dc": 1,
    "tr": 1,
    "inc": 2,
    "hdc-inc": 2,  # 2 hdc in the same stitch: one tap, two stitches
    "triple-inc": 3,  # 3 sc in the same stitch ("inc3sc"): one tap, three stitches
    "triple-dec": 1,  # 3 stitches worked together ("sc3tog"): one tap, one stitch
    "dec": 1,
    "ch": 0,
    "sl st": 0,
    # Actions that add no stitches but are still worth showing in the counter.
    "turn": 0,
    "fasten off": 0,
    "skip": 0,
    "mr": 0,
}

KNOWN_ACTIONS = frozenset(STITCHES_PRODUCED)


def base_stitch(name: str) -> str:
    """'sc blo' / 'sc flo' count like 'sc': loop modifiers don't change the count."""
    for suffix in (" blo", " flo"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


class Stitch(BaseModel):
    stitch: str
    count: int = Field(default=1, ge=1)


class Repeat(BaseModel):
    repeat: int = Field(ge=1)
    do: list["Step"]


Step = Union[Stitch, Repeat]
Repeat.model_rebuild()


class Round(BaseModel):
    id: str
    steps: list[Step]
    text: str = ""  # original pattern text, kept for review/reparsing
    total: int | None = None  # declared stitch count, e.g. the "(18)"
    needs_review: bool = False
    review_reason: str | None = None  # why the parser flagged it, shown in the review form

    def actions(self) -> list[str]:
        return _expand(self.steps)

    def stitch_count(self, slip_stitches: bool = False) -> int:
        """Stitches the round ends with. Slip stitches normally add none (joins), but a round that
        is made of them ("BLO 16 slst (16)") counts each one: ``slip_stitches=True``."""
        extra = {"sl st": 1} if slip_stitches else {}
        return sum({**STITCHES_PRODUCED, **extra}.get(base_stitch(a), 0) for a in self.actions())

    def is_consistent(self) -> bool:
        """True if the steps add up to the declared total (or none declared), counting
        slip stitches either way, because patterns differ."""
        return self.total is None or self.total in (self.stitch_count(), self.stitch_count(slip_stitches=True))


class Section(BaseModel):
    name: str
    rounds: list[Round]


class Pattern(BaseModel):
    name: str
    author: str | None = None
    source: str | None = None
    notes: str | None = None
    sections: list[Section]

    def flatten(self) -> list["Action"]:
        """Every tappable action in order. Counter progress is an index here."""
        out: list[Action] = []
        for section in self.sections:
            for rnd in section.rounds:
                actions = rnd.actions()
                for i, name in enumerate(actions, start=1):
                    out.append(
                        Action(
                            section=section.name,
                            round_id=rnd.id,
                            stitch=name,
                            position=i,
                            round_length=len(actions),
                            round_total=rnd.total,
                            round_text=rnd.text,
                        )
                    )
        return out


class Action(BaseModel):
    section: str
    round_id: str
    stitch: str
    position: int  # 1-based position within the round
    round_length: int
    round_total: int | None = None
    round_text: str = ""


def _expand(steps: list[Step]) -> list[str]:
    out: list[str] = []
    for step in steps:
        if isinstance(step, Stitch):
            out.extend([step.stitch] * step.count)
        else:
            out.extend(_expand(step.do) * step.repeat)
    return out
