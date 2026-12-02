"""In-memory background parse jobs.

Parsing a PDF with a local model takes minutes, so the upload route starts a job
and returns immediately; the page polls. One job runs at a time (the model is
the bottleneck), and jobs live only as long as the server process: a restart
drops them, which is fine for a single-user, self-hosted tool.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field

from .models import Pattern
from .parser.llm import ParseReport, backend_from_env, parse_pages

MAX_JOBS = 20  # finished jobs kept in memory; oldest are dropped


@dataclass
class Job:
    id: str
    filename: str
    status: str = "running"  # running | done | error | saved
    done: int = 0
    total: int = 0
    pattern: Pattern | None = None
    report: ParseReport = field(default_factory=ParseReport)
    error: str = ""
    saved_slug: str = ""


_jobs: dict[str, Job] = {}
_lock = threading.Lock()


def get(job_id: str) -> Job | None:
    with _lock:
        return _jobs.get(job_id)


def running() -> Job | None:
    with _lock:
        return next((j for j in _jobs.values() if j.status == "running"), None)


def current() -> Job | None:
    """The job worth showing on page load: the running one, else the latest unsaved result."""
    with _lock:
        live = [j for j in _jobs.values() if j.status in ("running", "done")]
        return next((j for j in live if j.status == "running"), live[-1] if live else None)


def start(pages: list[str], name: str, filename: str, backend_factory=None) -> Job:
    """Start a parse in a background thread. Caller must check ``running()`` first."""
    job = Job(id=uuid.uuid4().hex, filename=filename)
    with _lock:
        _jobs[job.id] = job
        for old_id in list(_jobs):  # dicts keep insertion order: oldest first
            if len(_jobs) <= MAX_JOBS:
                break
            if _jobs[old_id].status != "running":
                del _jobs[old_id]
    threading.Thread(
        target=_run, args=(job, pages, name, backend_factory or backend_from_env), daemon=True
    ).start()
    return job


def _run(job: Job, pages: list[str], name: str, backend_factory) -> None:
    def progress(done: int, total: int) -> None:
        job.done, job.total = done, total

    try:
        backend = backend_factory()
        # parse_pages fills job.report as it goes, so the page can show live counts
        pattern, report = parse_pages(pages, backend, name=name, progress=progress, report=job.report)
        job.pattern, job.report, job.status = pattern, report, "done"
    except Exception as e:  # noqa: BLE001 - any failure must end up on the page, not in a dead thread
        job.error, job.status = f"{type(e).__name__}: {e}", "error"
