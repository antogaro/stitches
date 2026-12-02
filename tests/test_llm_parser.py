"""LLM pipeline tests with a scripted fake backend (no model needed)."""

import pytest

from stitches.models import Round
from stitches.parser.llm import LLMSteps, _strip_fences, parse_pages
from stitches.parser.notation import NotationError, parse_notation
from stitches.parser.segment import find_rounds


class FakeBackend:
    """Returns scripted notation strings in order and records the prompts."""

    def __init__(self, *answers: str):
        self.answers = list(answers)
        self.calls: list[str] = []

    def complete(self, system, user, schema):
        self.calls.append(user)
        return LLMSteps(steps=self.answers.pop(0))


# --- notation --------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, actions, stitches",
    [
        ("6 sc", 6, 6),
        ("(sc, inc) x6", 12, 18),
        ("(2 sc, (ch, dc) x2) x4", 24, 16),
        ("dec x2", 2, 2),
        ("ch 2, 3 dc", 5, 3),
        ("4 sc, 26 sc blo, 4 sc", 34, 34),
        ("sl st, fasten off", 2, 0),
        ("hdc-inc, 4 sc, hdc-inc", 6, 8),
        ("4 sc, skip 7 stitches, 4 sc", 15, 8),
    ],
)
def test_notation(text, actions, stitches):
    r = Round(id="t", steps=parse_notation(text))
    assert (len(r.actions()), r.stitch_count()) == (actions, stitches)


@pytest.mark.parametrize("bad", ["", "sc,", "(sc", "banana 3", "sc inc", "6"])
def test_notation_errors(bad):
    with pytest.raises(NotationError):
        parse_notation(bad)


# --- segmentation ----------------------------------------------------------------

PAGE_4 = """Base
In joined rounds, we will make 2 identical pieces.
1.- 6 sc in MR (6)
2.- 6 inc (12)
3.- (1 sc, 1 inc) x6 (18)
Cut the yarn only on the yellow piece.
2.0 mm crochet hook or according to your yarn.
"""


def test_segment_numbered_rounds_and_section():
    rounds, section = find_rounds(PAGE_4)
    assert section == "Base"
    assert [(r.id, r.total) for r in rounds] == [("1", 6), ("2", 12), ("3", 18)]
    assert rounds[2].text == "(1 sc, 1 inc) x6 (18)"  # prose and the "2.0 mm" list item are ignored


def test_segment_wrapped_round_ranges_and_brackets():
    text = "PADDLE BLADE\nR1: Ch 9, starting from 2nd ch from hook: 8\nsc [8]\nR3-R6: Ch 1, turn, 10 sc [10] (4 rows)\n"
    rounds, section = find_rounds(text)
    assert section == "PADDLE BLADE"
    assert rounds[0].text == "Ch 9, starting from 2nd ch from hook: 8 sc [8]" and rounds[0].total == 8
    assert (rounds[1].id, rounds[1].total) == ("3-R6", 10)


def test_segment_no_total_does_not_swallow_prose():
    text = "1.- 6 sc in the ring\nThis is a long note about yarn and sc tension that is not part of the round.\n"
    rounds, _ = find_rounds(text)
    assert rounds[0].text == "6 sc in the ring" and rounds[0].total is None


def test_segment_section_carries_across_pages_and_continue_suffix():
    _, section = find_rounds(PAGE_4)
    rounds, section = find_rounds("PADDLE BLADE (Continue)\n5.- 6 sc (6)\n", section)
    assert section == "PADDLE BLADE" and rounds[0].section == "PADDLE BLADE"


def test_segment_page_without_rounds_finds_none():
    rounds, _ = find_rounds("Materials\nCotton yarn in thickness 2 or Sport.\n2.0 mm crochet hook.\n")
    assert rounds == []


# --- pipeline --------------------------------------------------------------------

PAGE = "Head\n3.- (1 sc, 1 inc) x6 (18)\n"


def test_good_round_needs_no_retry():
    backend = FakeBackend("(sc, inc) x6")
    pattern, report = parse_pages([PAGE], backend)
    rnd = pattern.sections[0].rounds[0]
    assert report.ok == 1 and report.retried == 0 and rnd.stitch_count() == 18
    assert rnd.text == "(1 sc, 1 inc) x6 (18)" and pattern.sections[0].name == "Head"


def test_wrong_count_is_retried_with_the_error():
    backend = FakeBackend("(sc, inc) x5", "(sc, inc) x6")  # 15 stitches, then fixed
    _, report = parse_pages([PAGE], backend)
    assert report.retried == 1 and report.ok == 1 and report.needs_review == 0
    assert "15 stitches" in backend.calls[1] and "18" in backend.calls[1]


def test_unfixable_round_is_flagged_for_review():
    backend = FakeBackend("(sc, inc) x5", "(sc, inc) x5", "(sc, inc) x5")
    pattern, report = parse_pages([PAGE], backend)
    rnd = pattern.sections[0].rounds[0]
    assert rnd.needs_review and rnd.steps == [] and rnd.text  # original text kept for review
    assert report.needs_review == 1 and report.retried == 2 and report.problems


def test_invalid_notation_is_retried():
    backend = FakeBackend("six sc", "6 sc")
    _, report = parse_pages(["1.- 6 sc (6)"], backend)
    assert report.ok == 1 and report.retried == 1


def test_round_ranges_expand():
    pattern, report = parse_pages(["R3-R6: Ch 1, turn, 10 sc [10]"], FakeBackend("ch, turn, 10 sc"))
    assert [r.id for r in pattern.sections[0].rounds] == ["3", "4", "5", "6"]
    assert report.rounds == 4


def test_no_total_is_accepted_but_counted():
    _, report = parse_pages(["1.- 6 sc in the ring"], FakeBackend("6 sc"))
    assert report.ok == 1 and report.no_total == 1


def test_page_without_rounds_makes_no_model_calls():
    backend = FakeBackend()
    pattern, _ = parse_pages(["Materials\nCotton yarn.\n"], backend)
    assert backend.calls == [] and pattern.sections == []


def test_model_errors_are_reported_not_fatal():
    class Broken:
        def complete(self, *a):
            raise ValueError("Invalid JSON: nope")

    pattern, report = parse_pages(["1.- 6 sc (6)"], Broken())
    assert pattern.sections[0].rounds[0].needs_review and "model error" in report.problems[0]


def test_strip_fences():
    assert _strip_fences('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert _strip_fences('{"a": 1}') == '{"a": 1}'
