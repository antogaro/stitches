from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import storage
from .parser import extract_text, split_rounds

BASE = Path(__file__).resolve().parent
app = FastAPI(title="Stitches")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")

MAX_PDF_BYTES = 20 * 1024 * 1024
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
    ctx = _counter_ctx(slug)
    index = ctx["index"]
    if command == "next":
        index = min(index + 1, ctx["total"])
    elif command == "back":
        index = max(index - 1, 0)
    elif command == "reset":
        index = 0
    else:
        raise HTTPException(404, "unknown command")
    storage.set_progress(slug, index)
    return templates.TemplateResponse(request, "_counter.html", _counter_ctx(slug))


# --- pdf parser -------------------------------------------------------------


@app.get("/parser", response_class=HTMLResponse)
def parser_view(request: Request):
    return templates.TemplateResponse(request, "parser.html", {"active": "parser"})


@app.post("/parser/upload", response_class=HTMLResponse)
async def parser_upload(request: Request, pdf: UploadFile = File(...)):
    data = await pdf.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(413, "PDF too large")
    try:
        text = extract_text(data)
    except Exception:  # noqa: BLE001 - pdfplumber raises many types on bad input
        raise HTTPException(400, "could not read that file as a PDF")
    return templates.TemplateResponse(
        request,
        "_parser_result.html",
        {"text": text, "rounds": split_rounds(text), "has_text": bool(text.strip())},
    )
