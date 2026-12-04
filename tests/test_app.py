from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stitches import storage
from stitches.models import Pattern, Repeat, Round, Stitch
from stitches.parser import split_rounds

SAMPLES = Path(__file__).resolve().parent.parent / "patterns"


def test_round_expansion_and_count():
    # *sc 1, inc* x6 -> 12 actions, 18 stitches
    rnd = Round(id="3", steps=[Repeat(repeat=6, do=[Stitch(stitch="sc"), Stitch(stitch="inc")])], total=18)
    assert len(rnd.actions()) == 12
    assert rnd.stitch_count() == 18
    assert rnd.is_consistent()


def test_inconsistent_round_detected():
    rnd = Round(id="1", steps=[Stitch(stitch="sc", count=5)], total=6)
    assert not rnd.is_consistent()


@pytest.mark.parametrize("path", sorted(SAMPLES.glob("*.yaml")), ids=lambda p: p.stem)
def test_sample_patterns_are_valid_and_consistent(path):
    import yaml

    pattern = Pattern.model_validate(yaml.safe_load(path.read_text()))
    for section in pattern.sections:
        for rnd in section.rounds:
            assert rnd.is_consistent(), f"{section.name} round {rnd.id}"


def test_split_rounds():
    text = "Rnd 1: 6 sc in MR (6)\nRnd 2: inc x6\n(12)\nRounds 3-4: sc around"
    assert split_rounds(text) == [
        ("1", "6 sc in MR (6)"),
        ("2", "inc x6 (12)"),
        ("3-4", "sc around"),
    ]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "PATTERNS_DIR", SAMPLES)
    monkeypatch.setattr(storage, "PROGRESS_DIR", tmp_path)
    from stitches.main import app

    return TestClient(app)


def test_pages_render(client):
    for url in ("/counter", "/patterns", "/parser", "/counter/amigurumi-bunny"):
        assert client.get(url).status_code == 200


def test_counter_next_back_reset(client):
    url = "/counter/amigurumi-bunny"
    assert "0 / " in client.get(url).text
    assert "1 / " in client.post(f"{url}/next").text
    assert "0 / " in client.post(f"{url}/back").text
    assert "0 / " in client.post(f"{url}/back").text  # clamped at 0
    client.post(f"{url}/next")
    assert "0 / " in client.post(f"{url}/reset").text


def test_unknown_pattern_and_command(client):
    assert client.get("/counter/nope").status_code == 404
    assert client.post("/counter/amigurumi-bunny/explode").status_code == 404
    assert client.get("/counter/..%2Fetc").status_code in (404, 405)


# --- voice control wiring -------------------------------------------------------------


def test_counter_page_has_voice_controls_and_command_hooks(client):
    page = client.get("/counter/amigurumi-bunny").text
    assert 'id="voice-toggle"' in page and 'id="voice-status"' in page
    assert 'data-cmd="next"' in page and 'data-cmd="back"' in page
    assert "/static/voice.js" in page
    # the voice buttons must survive htmx swapping the counter fragment
    fragment = client.post("/counter/amigurumi-bunny/next").text
    assert 'data-cmd="next"' in fragment and "voice-toggle" not in fragment
    assert client.get("/static/voice.js").status_code == 200


def test_concurrent_commands_never_lose_a_stitch(client):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: client.post("/counter/amigurumi-bunny/next"), range(30)))
    assert storage.get_progress("amigurumi-bunny") == 30


def test_voice_logic_with_node():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    test_file = Path(__file__).with_name("voice.test.mjs")
    result = subprocess.run([node, "--test", str(test_file)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
