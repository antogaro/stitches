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
        ("flo 60 sc", 60, 60),
        ("flo (4 sc, inc, 6 sc, inc, 4 sc), 18 hdc", 34, 36),
        ("37 sc, flo 10 sc, 37 sc", 84, 84),
        ("flo ((sc, inc) x6)", 12, 18),
        ("hdc-inc, 4 sc, hdc-inc", 6, 8),
        ("(sc, triple-inc, sc) x2", 6, 10),
        ("(sc, triple-dec, sc) x2", 6, 6),
        ("(sc, 3 sc together, sc) x2", 6, 6),
        ("2 sc, 2 sc tog, sc3tog", 4, 4),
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


def test_three_sc_together_is_resolved_with_the_printed_total():
    # Moogle pattern: "(1 sc, 3 sc together, 1 sc) x 2 [10]" means 3 sc in the SAME stitch.
    # The model reads it as a decrease (6 stitches); the printed 10 makes the code try the other reading.
    backend = FakeBackend("(sc, triple-dec, sc) x2")
    pattern, report = parse_pages(["Nose\n2: (1 sc, 3 sc together, 1 sc) x 2 [10]\n"], backend)
    rnd = pattern.sections[0].rounds[0]
    assert rnd.stitch_count() == 10 and not rnd.needs_review and report.retried == 0
    # ...and the same notation is left alone when the pattern really does mean a decrease
    pattern, _ = parse_pages(["Nose\n2: (1 sc, 3 sc together, 1 sc) x 2 [6]\n"], FakeBackend("(sc, triple-dec, sc) x2"))
    assert pattern.sections[0].rounds[0].stitch_count() == 6


def test_doubled_heading_text_is_cleaned():
    from stitches.parser.segment import _undouble

    assert [_undouble(w) for w in ("NNNooossseee", "TTaabbllee", "SSSuuummmmmmaaarrryyy")] == ["Nose", "Table", "Summary"]
    assert [_undouble(w) for w in ("Moogle", "Cotton", "Whiskers", "Bee", "PADDLE")] == ["Moogle", "Cotton", "Whiskers", "Bee", "PADDLE"]
    rounds, section = find_rounds("NNNooossseee\n1: 6 sc in magic ring [6]\n")
    assert section == "Nose" and rounds[0].section == "Nose"


def test_together_phrasing_and_resolution_end_to_end():
    # the model copies the pattern's wording; the notation parser understands it and the total picks the meaning
    pages = ["Nose\n3: 2 sc, 3 sc together, 4 sc, 3 sc together, 2 sc [14]\n"]
    pattern, report = parse_pages(pages, FakeBackend("2 sc, 3 sc together, 4 sc, 3 sc together, 2 sc"))
    assert pattern.sections[0].rounds[0].stitch_count() == 14 and report.needs_review == 0


def test_flag_reason_includes_what_the_model_wrote():
    pattern, _ = parse_pages(["1.- 6 sc (6)"], FakeBackend("5 sc", "5 sc", "5 sc"))
    assert "the model wrote: '5 sc'" in pattern.sections[0].rounds[0].review_reason


def test_unsupported_together_counts_are_rejected():
    for bad in ("4 sc together", "3 dc together"):
        with pytest.raises(NotationError):
            parse_notation(bad)


def _names(text):
    return Round(id="t", steps=parse_notation(text)).actions()


def test_loop_modifier_scope_and_forms():
    assert _names("flo 2 sc, sc") == ["sc flo", "sc flo", "sc"]  # only up to the next comma
    assert _names("sc, blo 2 sc") == ["sc", "sc blo", "sc blo"]
    assert _names("sc flo") == _names("flo sc") == _names("flo, sc".replace(",", ""))  # suffix, prefix
    assert _names("6 flo sc") == ["sc flo"] * 6
    assert _names("flo (sc, ch 2, inc)") == ["sc flo", "ch", "ch", "inc flo"]  # chains have no loop
    assert _names("flo ((sc, inc) x2)") == ["sc flo", "inc flo", "sc flo", "inc flo"]
    assert _names("flo flo sc") == ["sc flo"]  # doubling up is harmless


def test_loop_modifier_round_trips_through_editable_notation():
    from stitches.parser.notation import to_notation

    steps = parse_notation("flo (4 sc, inc), 18 hdc")
    assert [s for s in parse_notation(to_notation(steps))] == steps


@pytest.mark.parametrize("bad", ["flo", "sc, flo", "flo, sc", "flo ()"])
def test_dangling_loop_modifier_is_an_error(bad):
    with pytest.raises(NotationError):
        parse_notation(bad)


def test_pattern_text_with_front_loop_end_to_end():
    # Mimikyu body round 16, as printed in the PDF
    text = "Body\n16.- FLO (4 sc, 1 inc, 6 sc, 1 inc, 4 sc), 18 hdc (36)\n"
    pattern, report = parse_pages([text], FakeBackend("flo (4 sc, inc, 6 sc, inc, 4 sc), 18 hdc"))
    rnd = pattern.sections[0].rounds[0]
    assert report.needs_review == 0 and rnd.stitch_count() == 36
    assert rnd.actions()[0] == "sc flo" and rnd.actions()[-1] == "hdc"


def test_slip_stitch_rounds_count_their_slip_stitches():
    # Snorlax: "BLO 16 slst (16)" - the round IS slip stitches
    rnd = Round(id="3", steps=parse_notation("blo 16 sl st"), total=16)
    assert rnd.stitch_count() == 0 and rnd.stitch_count(slip_stitches=True) == 16 and rnd.is_consistent()
    # a joining slip stitch is still allowed to count for nothing
    assert Round(id="1", steps=parse_notation("12 dc, sl st"), total=12).is_consistent()
    # but a round that matches neither way is still flagged
    assert not Round(id="3", steps=parse_notation("blo 15 sl st"), total=16).is_consistent()


def test_inc3sc_abbreviation():
    assert _names("(2 sc, inc3sc) x4") == ["sc", "sc", "triple-inc"] * 4
    assert Round(id="3", steps=parse_notation("(2 sc, inc3sc) x4")).stitch_count() == 20  # Mepsi [20]
    assert _names("3 inc") == ["inc"] * 3  # three increases is a different thing
