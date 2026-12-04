"""Upload -> background job -> review -> save, with a fake model and a temp patterns dir."""

import re
import threading
import time

import pytest
from fastapi.testclient import TestClient

from stitches import jobs, storage
from stitches.parser.llm import BackendUnavailable, LLMSteps

PAGES = ["Base\n1.- 6 sc in MR (6)\n2.- 6 inc (12)\n3.- (1 sc, 1 inc) x6 (18)\n"]


class FakeBackend:
    """Answers by round text. Round 3 is always wrong, so it ends up flagged."""

    def __init__(self, gate: threading.Event | None = None):
        self.gate = gate

    def complete(self, system, user, schema):
        if self.gate:
            self.gate.wait(5)
        if "6 inc" in user:
            return LLMSteps(steps="6 inc")
        if "6 sc" in user:
            return LLMSteps(steps="6 sc")
        return LLMSteps(steps="(sc, inc) x5")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "PATTERNS_DIR", tmp_path / "patterns")
    monkeypatch.setattr(storage, "PROGRESS_DIR", tmp_path / "progress")
    monkeypatch.setattr(jobs, "_jobs", {})
    from stitches import main

    monkeypatch.setattr(main, "extract_pages", lambda data: PAGES)
    monkeypatch.setattr(jobs, "backend_from_env", lambda: FakeBackend())
    return TestClient(main.app)


def upload(client, name="mimikyu-pattern.pdf"):
    r = client.post("/parser/upload", files={"pdf": (name, b"%PDF-fake", "application/pdf")})
    assert r.status_code == 200
    return r


def finish(job_id):
    for _ in range(100):
        if jobs.get(job_id).status != "running":
            return
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def job_id_of(response):
    return re.search(r"/parser/jobs/([0-9a-f]{32})", response.text).group(1)


FORM = {"name": "Test", "slug": "test-pattern", "s0": "Base", "r0_0": "6 sc", "r0_1": "6 inc", "r0_2": "(sc, inc) x6"}


def test_upload_starts_a_polling_job_then_shows_review(env):
    r = upload(env)
    assert 'hx-trigger="every 2s"' in r.text
    jid = job_id_of(r)
    finish(jid)
    page = env.get(f"/parser/jobs/{jid}").text
    assert "Review" in page and "needs review" in page
    assert "Why it needs review: it expands to 15 stitches but the pattern says 18" in page
    assert 'value="6 sc"' in page and 'name="r0_2" value=""' in page  # the flagged round is empty to fill in
    assert 'value="mimikyu-pattern"' in page  # slug suggested from the file name


def test_save_writes_a_valid_pattern(env):
    jid = job_id_of(upload(env))
    finish(jid)
    r = env.post(f"/parser/jobs/{jid}/save", data=FORM)
    assert "Saved" in r.text and "/counter/test-pattern" in r.text
    pattern = storage.get_pattern("test-pattern")
    assert [x.id for x in pattern.sections[0].rounds] == ["1", "2", "3"]
    assert all(x.is_consistent() and not x.needs_review for x in pattern.sections[0].rounds)
    assert pattern.sections[0].rounds[2].text == "(1 sc, 1 inc) x6 (18)"  # original text kept


def test_saved_pattern_works_in_the_counter(env):
    jid = job_id_of(upload(env))
    finish(jid)
    env.post(f"/parser/jobs/{jid}/save", data=FORM)
    assert env.get("/counter/test-pattern").status_code == 200
    assert "1 / 24" in env.post("/counter/test-pattern/next").text  # 6 + 6 + 12 taps


def test_bad_notation_is_reported_and_nothing_is_saved(env):
    jid = job_id_of(upload(env))
    finish(jid)
    r = env.post(f"/parser/jobs/{jid}/save", data={**FORM, "r0_2": "banana 3"})
    assert "Fix the highlighted rounds" in r.text and "unknown stitch" in r.text
    assert 'value="banana 3"' in r.text  # the user's edit is kept in the form
    assert storage.get_pattern("test-pattern") is None


def test_inconsistent_edit_is_saved_but_flagged(env):
    jid = job_id_of(upload(env))
    finish(jid)
    r = env.post(f"/parser/jobs/{jid}/save", data={**FORM, "r0_2": "(sc, inc) x5"})
    assert "marked for review" in r.text
    assert storage.get_pattern("test-pattern").sections[0].rounds[2].needs_review


def test_empty_field_leaves_the_round_out(env):
    jid = job_id_of(upload(env))
    finish(jid)
    env.post(f"/parser/jobs/{jid}/save", data={**FORM, "r0_2": ""})
    assert [x.id for x in storage.get_pattern("test-pattern").sections[0].rounds] == ["1", "2"]


@pytest.mark.parametrize("slug", ["../evil", "Has Space", "", "-x"])
def test_bad_slugs_are_rejected(env, slug):
    jid = job_id_of(upload(env))
    finish(jid)
    r = env.post(f"/parser/jobs/{jid}/save", data={**FORM, "slug": slug})
    assert "File name" in r.text
    assert not list(storage.PATTERNS_DIR.glob("*")) if storage.PATTERNS_DIR.exists() else True


def test_existing_pattern_is_not_overwritten(env):
    jid = job_id_of(upload(env))
    finish(jid)
    env.post(f"/parser/jobs/{jid}/save", data=FORM)
    jid2 = job_id_of(upload(env))
    finish(jid2)
    r = env.post(f"/parser/jobs/{jid2}/save", data=FORM)
    assert "already exists" in r.text


def test_second_upload_while_running_shows_the_running_job(env, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(jobs, "backend_from_env", lambda: FakeBackend(gate))
    first = upload(env)
    second = upload(env)
    assert job_id_of(first) == job_id_of(second) and "already being parsed" in second.text
    gate.set()
    finish(job_id_of(first))


def test_parser_page_reloads_the_current_job(env):
    jid = job_id_of(upload(env))
    finish(jid)
    assert f"/parser/jobs/{jid}" in env.get("/parser").text


def test_unreachable_model_server_becomes_a_readable_error(env, monkeypatch):
    def down():
        raise BackendUnavailable("cannot reach the LLM server at http://localhost:11434/v1 (is it running?)")

    monkeypatch.setattr(jobs, "backend_from_env", down)
    jid = job_id_of(upload(env))
    finish(jid)
    assert "cannot reach the LLM server" in env.get(f"/parser/jobs/{jid}").text


def test_unknown_job_and_unreadable_pdf(env, monkeypatch):
    assert "gone" in env.get("/parser/jobs/" + "0" * 32).text
    assert "Nothing to save" in env.post("/parser/jobs/" + "0" * 32 + "/save", data=FORM).text

    from stitches import main

    def boom(data):
        raise ValueError("not a pdf")

    monkeypatch.setattr(main, "extract_pages", boom)
    assert "Could not read" in upload(env).text
