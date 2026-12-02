"""Command line: parse a PDF and report how well it went.

    python -m stitches.parser pattern.pdf --pages 2-4           # try a few pages first
    python -m stitches.parser pattern.pdf --save my-pattern     # write patterns/my-pattern.yaml

Backend is chosen with the STITCHES_LLM_* environment variables (see llm.py).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .. import storage
from .base import extract_pages
from .llm import backend_from_env, parse_pages


def _page_range(spec: str | None, n: int) -> list[int]:
    if not spec:
        return list(range(n))
    lo, _, hi = spec.partition("-")
    return list(range(int(lo) - 1, min(int(hi or lo), n)))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--pages", help="1-based page or range, e.g. 3 or 2-5 (default: all)")
    ap.add_argument("--save", metavar="SLUG", help="save the result to patterns/SLUG.yaml")
    ap.add_argument("--name", help="pattern name (default: file name)")
    args = ap.parse_args()

    all_pages = extract_pages(args.pdf.read_bytes())
    wanted = _page_range(args.pages, len(all_pages))
    pages = [all_pages[i] if i in wanted else "" for i in range(len(all_pages))]

    pattern, report = parse_pages(
        pages, backend_from_env(), name=args.name or args.pdf.stem, progress=lambda done, total: print(f"{done}/{total} rounds", file=sys.stderr)
    )

    for section in pattern.sections:
        print(f"\n== {section.name}")
        for r in section.rounds:
            mark = "REVIEW" if r.needs_review else ("ok" if r.total is not None else "ok, no total")
            print(f"  {r.id:>4}  {r.text:<45} {mark}")
    print(
        f"\n{report.rounds} rounds: {report.ok} ok ({report.no_total} without a total to check), "
        f"{report.needs_review} need review, {report.retried} retries"
    )
    for p in report.problems:
        print(f"  - {p}")

    if args.save:
        storage.save_pattern(args.save, pattern)
        print(f"saved to {storage.PATTERNS_DIR / (args.save + '.yaml')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
