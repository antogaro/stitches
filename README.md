# Stitches

Self-hosted, hands-free crochet stitch counter and pattern parser.

- **Counter**: step through a pattern one stitch at a time (buttons and keys now; voice planned).
- **Patterns**: list of YAML patterns in `patterns/`, with saved progress.
- **PDF parser**: upload a PDF, a local (or Claude) model translates each round, the app checks it against the printed stitch count, you review and save.

## Run

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/uvicorn stitches.main:app --reload
# http://127.0.0.1:8000
```

Tests: `.venv/bin/pytest`

Config (env vars): `STITCHES_PATTERNS`, `STITCHES_PROGRESS` to relocate the data directories.

## Pattern format

See `patterns/amigurumi-bunny.yaml`. A round is a list of steps; a step is either
`{stitch: sc, count: 6}` or `{repeat: 6, do: [...]}`. `total` is the stitch count written
at the end of the round, `(18)`. It is not the number of taps: an `inc` is one tap but adds
two stitches. Chains and slip stitches add none. `Round.is_consistent()` checks the steps
against `total`, which is how the parser will validate its output.

## PDF parser

Code finds the rounds (ids, section headings, printed totals); the model only translates one
round at a time into a small notation (`(sc, inc) x6`), which is parsed and checked
against the printed stitch count. Rounds that fail are retried, then flagged in the review form.

To get Ollama running:

```sh
sudo zypper install ollama && sudo systemctl enable --now ollama
ollama pull qwen2.5:7b-instruct
```

Then use the **PDF parser** tab, or from the command line:
`.venv/bin/python -m stitches.parser pattern.pdf --pages 3-5 [--save my-slug]`.
Roughly 3 seconds per round on CPU.

| Variable | Meaning |
|---|---|
| `STITCHES_LLM_BACKEND` | `local` (default) or `anthropic` (needs `pip install -e '.[claude]'` and `ANTHROPIC_API_KEY`) |
| `STITCHES_LLM_URL` | local only, any OpenAI-compatible server (default Ollama, `http://localhost:11434/v1`) |
| `STITCHES_LLM_MODEL` | default `qwen2.5:7b-instruct` / `claude-opus-5-5` |
| `STITCHES_LLM_STRICT_SCHEMA=1` | local only: constrained JSON output (needs Ollama >= 0.5; openSUSE ships 0.3.x) |

Known limits: "matches the printed count" means the stitches add up, not that the order is right;
rounds written like `R10 (Border...)` are not recognised; assembly text between rounds is dropped;
scanned PDFs need OCR (not implemented); parse jobs live in memory and are lost on restart.

## Roadmap

1. Voice commands in the browser (Vosk with a small grammar: next / back / undo).
2. Parser: more round formats, instruction steps between rounds, OCR.
