# Stitches

Self-hosted, hands-free crochet stitch counter and pattern parser.

- **Counter**: step through a pattern one stitch at a time (buttons and keys now; voice planned).
- **Patterns**: list of YAML patterns in `patterns/`, with saved progress.
- **PDF parser**: extracts text and splits rounds (rule-based and LLM parsing planned).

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

## Roadmap

1. Voice commands in the browser (Vosk with a small grammar: next / back / undo).
2. `RuleParser`: pattern text to steps, validated against the round totals.
3. `LLMParser` fallback through an OpenAI-compatible endpoint (Ollama / llama.cpp).
4. Review/edit UI in the parser view, then save to `patterns/`.

Note: microphone access needs `localhost` or HTTPS.
