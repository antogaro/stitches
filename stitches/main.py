from __future__ import annotations

import threading
from pathlib import Path

import re

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import jobs, storage
from .models import Pattern, Round, Section
from .parser.base import extract_pages
from .parser.notation import NotationError, parse_notation, to_notation

BASE = Path(__file__).resolve().parent
app = FastAPI(title="Stitches")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")

MAX_PDF_BYTES = 20 * 1024 * 1024
_counter_lock = threading.Lock()  # read-modify-write of the saved position
UPCOMING = 5  # how many upcoming stitches the counter previews


@app.get("/")
def index() -> RedirectResponse:
    return RedirectResponse("/counter")


# --- pattern list -----------------------------------------------------------


@app.get("/patterns", response_class=HTMLResponse)
def patterns_view(request: Request):
    items = [
        {"slug": slug, "pattern": p, "actions": len(p.flatten()), "progress": storage.get_progress(slug)}
        for slug, p in storage.list_patterns().items()
    ]
    return templates.TemplateResponse(request, "patterns.html", {"items": items, "active": "patterns"})


# --- counter ----------------------------------------------------------------


@app.get("/counter", response_class=HTMLResponse)
def counter_select(request: Request):
    return templates.TemplateResponse(
        request, "counter_select.html", {"patterns": storage.list_patterns(), "active": "counter"}
    )


def _counter_ctx(slug: str) -> dict:
    pattern = storage.get_pattern(slug)
    if pattern is None:
        raise HTTPException(404, "pattern not found")
    actions = pattern.flatten()
    index = min(max(storage.get_progress(slug), 0), len(actions))
    done = index >= len(actions)
    return {
        "slug": slug,
        "pattern": pattern,
        "index": index,
        "total": len(actions),
        "done": done,
        "current": None if done else actions[index],
        "upcoming": [a.stitch for a in actions[index + 1 : index + 1 + UPCOMING]],
        "active": "counter",
    }


@app.get("/counter/{slug}", response_class=HTMLResponse)
def counter_view(request: Request, slug: str):
    return templates.TemplateResponse(request, "counter.html", _counter_ctx(slug))


@app.post("/counter/{slug}/{command}", response_class=HTMLResponse)
def counter_command(request: Request, slug: str, command: str):
    """next / back / reset. Returns just the counter fragment for htmx."""
    if command not in ("next", "back", "reset"):
        raise HTTPException(404, "unknown command")
    with _counter_lock:
        ctx = _counter_ctx(slug)
        index = ctx["index"]
        if command == "next":
            index = min(index + 1, ctx["total"])
        elif command == "back":
            index = max(index - 1, 0)
        else:
            index = 0
        storage.set_progress(slug, index)
        ctx = _counter_ctx(slug)
    return templates.TemplateResponse(request, "_counter.html", ctx)


# --- pdf parser -------------------------------------------------------------
#
# upload -> background job (polled) -> review form -> save to patterns/


def _fragment(request: Request, template: str, **ctx):
    return templates.TemplateResponse(request, template, ctx)


def _error(request: Request, message: str):
    return _fragment(request, "_parser_error.html", message=message)


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _review(request: Request, job: jobs.Job, form=None, errors=None, problems=None):
    """Render the review form. ``form`` holds the user's edits when re-rendering after an error."""
    errors = errors or {}
    sections = []
    for si, sec in enumerate(job.pattern.sections):
        rows = []
        for ri, rnd in enumerate(sec.rounds):
            key = f"r{si}_{ri}"
            notation = form.get(key, "") if form is not None else to_notation(rnd.steps)
            rows.append(
                {"key": key, "id": rnd.id, "text": rnd.text, "total": rnd.total, "flag": rnd.needs_review, "reason": rnd.review_reason,
                 "notation": notation, "error": errors.get(key)}
            )
        sections.append({"key": f"s{si}", "name": form.get(f"s{si}", sec.name) if form is not None else sec.name, "rounds": rows})
    return _fragment(
        request,
        "_parser_review.html",
        job=job,
        sections=sections,
        name=(form.get("name") if form is not None else None) or job.pattern.name,
        slug=(form.get("slug") if form is not None else None) or _slugify(job.pattern.name),
        problems=problems or [],
    )


@app.get("/parser", response_class=HTMLResponse)
def parser_view(request: Request):
    return templates.TemplateResponse(request, "parser.html", {"active": "parser", "job": jobs.current()})


@app.post("/parser/upload", response_class=HTMLResponse)
async def parser_upload(request: Request, pdf: UploadFile = File(...)):
    busy = jobs.running()
    if busy:
        return _fragment(request, "_parser_job.html", job=busy, notice="Another PDF is already being parsed; showing it.")
    data = await pdf.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(413, "PDF too large")
    try:
        pages = await run_in_threadpool(extract_pages, data)
    except Exception:  # noqa: BLE001 - pdfplumber raises many types on bad input
        return _error(request, "Could not read that file as a PDF.")
    if not any(p.strip() for p in pages):
        return _error(request, "No text found. This is probably a scanned PDF (OCR is not implemented yet).")
    filename = pdf.filename or "pattern.pdf"
    name = filename.rsplit(".", 1)[0].replace("-", " ").replace("_", " ").strip().title() or "Pattern"
    job = jobs.start(pages, name, filename)
    return _fragment(request, "_parser_job.html", job=job)


@app.get("/parser/jobs/{job_id}", response_class=HTMLResponse)
def parser_job(request: Request, job_id: str):
    job = jobs.get(job_id)
    if job is None:
        return _error(request, "That parse is gone (the server was restarted). Upload the PDF again.")
    if job.status == "running":
        return _fragment(request, "_parser_job.html", job=job)
    if job.status == "error":
        return _error(request, f"Parsing failed: {job.error}")
    if job.status == "saved":
        return _fragment(request, "_parser_saved.html", job=job)
    return _review(request, job)


@app.post("/parser/jobs/{job_id}/save", response_class=HTMLResponse)
async def parser_save(request: Request, job_id: str):
    job = jobs.get(job_id)
    if job is None or job.pattern is None or job.status != "done":
        return _error(request, "Nothing to save for this parse.")
    form = await request.form()
    name = (form.get("name") or "").strip() or job.pattern.name
    slug = (form.get("slug") or "").strip()

    problems: list[str] = []
    errors: dict[str, str] = {}
    sections: list[Section] = []
    for si, sec in enumerate(job.pattern.sections):
        rounds: list[Round] = []
        for ri, rnd in enumerate(sec.rounds):
            key = f"r{si}_{ri}"
            notation = (form.get(key) or "").strip()
            if not notation:
                continue  # an empty field leaves the round out
            try:
                steps = parse_notation(notation)
            except NotationError as e:
                errors[key] = str(e)
                continue
            edited = Round(id=rnd.id, steps=steps, text=rnd.text, total=rnd.total)
            edited.needs_review = not edited.is_consistent()  # saved, but still marked
            if edited.needs_review:
                edited.review_reason = f"it expands to {edited.stitch_count()} stitches but the pattern says {edited.total}"
            rounds.append(edited)
        if rounds:
            sections.append(Section(name=(form.get(f"s{si}") or sec.name).strip(), rounds=rounds))

    if errors:
        problems.append("Fix the highlighted rounds (or empty them to leave them out).")
    if not storage.SLUG_RE.match(slug):
        problems.append("File name: use lowercase letters, digits and dashes, starting with a letter or digit.")
    elif slug in storage.list_patterns() or (storage.PATTERNS_DIR / f"{slug}.yaml").exists():
        problems.append(f"A pattern called {slug!r} already exists. Pick another file name.")
    if not sections and not errors:
        problems.append("There are no rounds to save.")
    if problems:
        return _review(request, job, form=form, errors=errors, problems=problems)

    storage.save_pattern(slug, Pattern(name=name, sections=sections))
    job.status, job.saved_slug = "saved", slug
    flagged = sum(r.needs_review for s in sections for r in s.rounds)
    return _fragment(
        request, "_parser_saved.html", job=job, rounds=sum(len(s.rounds) for s in sections), flagged=flagged
    )
