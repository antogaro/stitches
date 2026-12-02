"""Flat-file storage: patterns as YAML, counter progress as a tiny JSON file."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import yaml

from .models import Pattern

ROOT = Path(__file__).resolve().parent.parent
PATTERNS_DIR = Path(os.environ.get("STITCHES_PATTERNS", ROOT / "patterns"))
PROGRESS_DIR = Path(os.environ.get("STITCHES_PROGRESS", ROOT / "progress"))

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def list_patterns() -> dict[str, Pattern]:
    """slug -> Pattern for every valid YAML file. Broken files are skipped."""
    found: dict[str, Pattern] = {}
    for path in sorted(PATTERNS_DIR.glob("*.yaml")):
        if not SLUG_RE.match(path.stem):
            continue
        try:
            found[path.stem] = Pattern.model_validate(yaml.safe_load(path.read_text()))
        except Exception:  # noqa: BLE001 - one bad file must not break the list
            continue
    return found


def get_pattern(slug: str) -> Pattern | None:
    # Look up in the listing rather than building a path from user input.
    return list_patterns().get(slug)


def save_pattern(slug: str, pattern: Pattern) -> None:
    if not SLUG_RE.match(slug):
        raise ValueError(f"invalid slug: {slug!r}")
    PATTERNS_DIR.mkdir(parents=True, exist_ok=True)
    data = pattern.model_dump(mode="json", exclude_none=True)
    (PATTERNS_DIR / f"{slug}.yaml").write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    )


def _progress_path(slug: str) -> Path:
    if not SLUG_RE.match(slug):
        raise ValueError(f"invalid slug: {slug!r}")
    return PROGRESS_DIR / f"{slug}.json"


def get_progress(slug: str) -> int:
    try:
        return int(json.loads(_progress_path(slug).read_text())["index"])
    except (FileNotFoundError, KeyError, ValueError):
        return 0


def set_progress(slug: str, index: int) -> None:
    PROGRESS_DIR.mkdir(parents=True, exist_ok=True)
    _progress_path(slug).write_text(json.dumps({"index": index}))
