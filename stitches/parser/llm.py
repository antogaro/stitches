"""LLM-based pattern parsing.

Code finds the rounds (``segment.py``): ids, section headings and the printed
stitch totals. The model's only job is to translate ONE round's instruction text
into the normalized notation of ``notation.py``. Each answer is then checked:

    notation parses?  ->  steps expand to the printed "(18)" total?

Failures are sent back to the model with the exact error, up to MAX_RETRIES
times. Rounds that still fail are kept with ``needs_review=True`` for the review UI.
(An earlier design let the model read whole pages; a 7B model skipped rounds,
invented some on pages with none, and made up section names.)

Backends (env vars):
    STITCHES_LLM_BACKEND   local (default) | anthropic
    STITCHES_LLM_URL       local only; any OpenAI-compatible server
                           (default http://localhost:11434/v1 = Ollama; llama-server is :8080/v1)
    STITCHES_LLM_MODEL     default qwen2.5:7b-instruct (local) / claude-opus-5-5 (anthropic)
    STITCHES_LLM_TIMEOUT   seconds per request, default 1800 (CPU inference is slow)
    STITCHES_LLM_STRICT_SCHEMA=1
                           local only: send a JSON schema for constrained decoding. Needs
                           Ollama >= 0.5 or llama-server; older servers (openSUSE ships 0.3.x)
                           ignore it, so the default is plain JSON mode + shape in the prompt.
    ANTHROPIC_API_KEY      anthropic only (the SDK reads it)
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol, TypeVar

from pydantic import BaseModel

from ..models import Pattern, Repeat, Round, Section, Stitch
from .notation import NotationError, parse_notation
from .segment import RawRound, find_rounds

T = TypeVar("T", bound=BaseModel)

# --- what the model returns ---------------------------------------------------


class LLMSteps(BaseModel):
    steps: str  # normalized notation


SYSTEM_PROMPT = """\
You translate ONE crochet round or row into a compact notation. Output JSON only: {"steps": "<notation>"}

NOTATION:
  - comma-separated actions, in order
  - "6 sc" is six single crochets; "sc" alone is one
  - repeats use parentheses: "(sc, inc) x6" - groups may nest
  - only these stitch names: sc, hdc, dc, tr, inc, dec, hdc-inc, triple-inc, triple-dec, ch, sl st, turn, fasten off, skip
  - back/front loop only: put "blo" / "flo" in front of the stitches it applies to, up to the next comma:
    "flo 60 sc", "flo (4 sc, inc, 4 sc), 18 hdc", "37 sc, flo 10 sc, 37 sc". To cover several items
    use parentheses: "flo ((sc, inc) x6)". "In FLO, sc 8" is "flo 8 sc"
  - "triple-inc" is 3 sc worked into the SAME stitch ("inc3sc", "3 sc in the same stitch");
    "3 inc" (with a space) is three increases in a row, which is different and stays "3 inc".
    A number glued to inc, like "3inc", is the abbreviation for 3 sc in the same stitch: triple-inc
  - "triple-dec" is 3 stitches worked together into one ("sc3tog", "3 sc together")
  - careful: some patterns write "3 sc together" but mean 3 sc in the same stitch. If unsure, pick
    triple-dec; the printed total is checked afterwards and the other one is tried automatically
  - US terms. Expand anything else into these
  - "6 inc" means six increases, not six stitches: write "6 inc"
  - "MR" / "magic ring" is not a stitch: leave it out ("6 sc in MR" is "6 sc")
  - "sc in each st around" with a printed total of 24 is "24 sc"
  - ignore colour changes and prose that is not a stitch instruction
  - translate exactly what the text says; the printed total is only there to help you
    with phrases like "around"

EXAMPLES
  (1 sc, 1 inc) x6 (18)                -> {"steps": "(sc, inc) x6"}
  Ch 1, turn: inc, 6 sc, inc [10]      -> {"steps": "ch, turn, inc, 6 sc, inc"}
  *sc 2, dec*, repeat around (12)      -> {"steps": "(2 sc, dec) x3"}
  2 sl st, fasten off.                 -> {"steps": "2 sl st, fasten off"}
  FLO (4 sc, 1 inc, 4 sc), 18 hdc (31) -> {"steps": "flo (4 sc, inc, 4 sc), 18 hdc"}
  BLO sc around (52)                   -> {"steps": "blo 52 sc"}
  (sc 2, 3inc) x4 [20]                 -> {"steps": "(2 sc, triple-inc) x4"}
"""

USER_TEMPLATE = "ROUND TEXT: {text}\nPRINTED TOTAL: {total}"

RETRY_TEMPLATE = """\
Your previous answer for this round was wrong.

ROUND TEXT: {text}
PRINTED TOTAL: {total}
Your steps: {steps}
Problem: {problem}

Answer again for this round only.
"""


class BackendUnavailable(RuntimeError):
    """The model server can't be used at all (down, wrong URL, model not pulled).
    Unlike a bad answer, retrying per round is pointless, so this aborts the parse."""


# --- backends ---------------------------------------------------------------------


class Backend(Protocol):
    def complete(self, system: str, user: str, schema: type[T]) -> T: ...


class LocalBackend:
    """Any OpenAI-compatible server with JSON-schema constrained output
    (Ollama, llama.cpp's llama-server, vLLM, ...)."""

    def __init__(self, url: str, model: str, timeout: float, strict_schema: bool = False):
        self.url = url.rstrip("/") + "/chat/completions"
        self.model = model
        self.timeout = timeout
        self.strict_schema = strict_schema

    def complete(self, system: str, user: str, schema: type[T]) -> T:
        shape = json.dumps(schema.model_json_schema())
        if self.strict_schema:
            response_format = {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema(), "strict": True},
            }
        else:
            response_format = {"type": "json_object"}
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": f"{system}\nReply with a single JSON object matching this JSON schema:\n{shape}"},
                {"role": "user", "content": user},
            ],
            "response_format": response_format,
        }
        req = urllib.request.Request(
            self.url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - URL is operator config
                data = json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                detail = e.read()[:200].decode("utf-8", "replace")
                raise BackendUnavailable(f"LLM server at {self.url} answered {e.code}: {detail}") from e
            raise
        except urllib.error.URLError as e:
            if isinstance(e.reason, ConnectionRefusedError):
                raise BackendUnavailable(f"cannot reach the LLM server at {self.url} (is it running?)") from e
            raise
        return schema.model_validate_json(_strip_fences(data["choices"][0]["message"]["content"]))


def _strip_fences(text: str) -> str:
    """Models sometimes wrap JSON in ```json ... ``` despite being told not to."""
    text = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return m.group(1) if m else text


class AnthropicBackend:
    def __init__(self, model: str, timeout: float):
        import anthropic  # optional dependency: pip install '.[claude]'

        self.client = anthropic.Anthropic(timeout=timeout)
        self.model = model

    def complete(self, system: str, user: str, schema: type[T]) -> T:
        response = self.client.messages.parse(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
        )
        if response.stop_reason == "refusal":
            raise RuntimeError(f"model declined this request: {response.stop_details}")
        if response.parsed_output is None:
            raise RuntimeError(f"no parsed output (stop_reason={response.stop_reason})")
        return response.parsed_output


def backend_from_env() -> Backend:
    kind = os.environ.get("STITCHES_LLM_BACKEND", "local")
    timeout = float(os.environ.get("STITCHES_LLM_TIMEOUT", "1800"))
    if kind == "local":
        return LocalBackend(
            os.environ.get("STITCHES_LLM_URL", "http://localhost:11434/v1"),
            os.environ.get("STITCHES_LLM_MODEL", "qwen2.5:7b-instruct"),
            timeout,
            strict_schema=os.environ.get("STITCHES_LLM_STRICT_SCHEMA") == "1",
        )
    if kind == "anthropic":
        return AnthropicBackend(os.environ.get("STITCHES_LLM_MODEL", "claude-opus-5-5"), timeout)
    raise ValueError(f"STITCHES_LLM_BACKEND must be 'local' or 'anthropic', not {kind!r}")


# --- pipeline ---------------------------------------------------------------------

RANGE_RE = re.compile(r"^\D*(\d+)\s*[-–]\s*\D*(\d+)\D*$")
MAX_RETRIES = 2


@dataclass
class ParseReport:
    rounds: int = 0
    ok: int = 0
    needs_review: int = 0
    no_total: int = 0  # accepted, but nothing to check them against
    retried: int = 0
    problems: list[str] = field(default_factory=list)


def _expand_ids(round_id: str) -> list[str]:
    """'3-6' / '3-R6' -> ['3','4','5','6'] (capped); anything else stays as one id."""
    m = RANGE_RE.match(round_id)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo < hi <= lo + 200:
            return [str(n) for n in range(lo, hi + 1)]
    digits = re.sub(r"[^\d]", "", round_id)
    return [digits or round_id.strip()]


def _check(raw: RawRound, steps_text: str) -> tuple[list | None, str | None]:
    """Parse and verify one model answer. Returns (steps, None) or (None, problem)."""
    try:
        steps = parse_notation(steps_text)
    except NotationError as e:
        return None, f"the notation is invalid ({e})"
    rnd = Round(id=raw.id, steps=steps, total=raw.total)
    if rnd.is_consistent():
        return steps, None
    # "3 sc together" is ambiguous (decrease or 3-in-one-stitch). The printed total tells them apart.
    swapped = _swap_triples(steps)
    if swapped is not None and Round(id=raw.id, steps=swapped, total=raw.total).is_consistent():
        return swapped, None
    return None, f"it expands to {rnd.stitch_count()} stitches but the pattern says {raw.total}"


_TRIPLE_SWAP = {"triple-inc": "triple-dec", "triple-dec": "triple-inc"}


def _swap_triples(steps: list) -> list | None:
    """Copy of ``steps`` with triple-inc and triple-dec exchanged; None if it has neither."""
    found = False

    def swap(items):
        nonlocal found
        out = []
        for step in items:
            if isinstance(step, Stitch):
                name = _TRIPLE_SWAP.get(step.stitch)
                found = found or name is not None
                out.append(Stitch(stitch=name or step.stitch, count=step.count))
            else:
                out.append(Repeat(repeat=step.repeat, do=swap(step.do)))
        return out

    swapped = swap(steps)
    return swapped if found else None


def parse_pages(
    pages: list[str],
    backend: Backend,
    name: str = "Untitled",
    progress=lambda done, total: None,
    report: ParseReport | None = None,
) -> tuple[Pattern, ParseReport]:
    """``progress(done, total)`` is called before each round, and once at the end.
    Pass your own ``report`` to watch its counters update while parsing runs."""
    report = report if report is not None else ParseReport()
    found: list[RawRound] = []
    section_name = ""
    for page_no, page in enumerate(pages, start=1):
        raws, section_name = find_rounds(page, section_name, page_no)
        found.extend(raws)

    sections: list[Section] = []
    for done, raw in enumerate(found):
        progress(done, len(found))
        built = _resolve(raw, backend, report)
        if sections and sections[-1].name == raw.section:
            sections[-1].rounds.extend(built)
        else:
            sections.append(Section(name=raw.section, rounds=built))
    progress(len(found), len(found))

    return Pattern(name=name, sections=sections), report


def _resolve(raw: RawRound, backend: Backend, report: ParseReport) -> list[Round]:
    total = raw.total if raw.total is not None else "none"
    user = USER_TEMPLATE.format(text=raw.text, total=total)
    steps: list | None = None
    problem: str | None = "no answer"
    answer = ""

    for attempt in range(1 + MAX_RETRIES):
        if attempt:
            report.retried += 1
            user = RETRY_TEMPLATE.format(text=raw.text, total=total, steps=answer, problem=problem)
        try:
            answer = backend.complete(SYSTEM_PROMPT, user, LLMSteps).steps
        except (ValueError, OSError) as e:  # bad JSON / schema mismatch / server hiccup
            problem = f"model error: {type(e).__name__}: {str(e).splitlines()[0][:100]}"
            continue
        steps, problem = _check(raw, answer)
        if steps is not None:
            break

    out: list[Round] = []
    for rid in _expand_ids(raw.id):
        report.rounds += 1
        if steps is not None:
            report.ok += 1
            report.no_total += raw.total is None
            out.append(Round(id=rid, steps=steps, text=raw.text, total=raw.total))
        else:
            report.needs_review += 1
            why = f"{problem}; the model wrote: {answer!r}" if answer else problem
            report.problems.append(f"{raw.section} round {rid}: {why}")
            out.append(
                Round(id=rid, steps=[], text=raw.text, total=raw.total, needs_review=True, review_reason=why)
            )
    return out
