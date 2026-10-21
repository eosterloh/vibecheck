# Quickstart

You need Python 3.12 and [uv](https://docs.astral.sh/uv/). No API key is required for the offline path.

```bash
uv sync
uv run python -m rag_app --port 8851 &
uv run evalbot init --url http://127.0.0.1:8851/ask --docs demos/rag_app/docs \
  --seeds demos/seeds.txt --n 40 --seed 7
uv run evalbot baseline
uv run evalbot check --target-url http://127.0.0.1:8851/ask
```

Exit codes: `0` pass, `1` fail, `2` warn when `--fail-on warn` is set, `3` infra error. An infra error is not a pass.

`ANSWER_BACKEND=llm` makes the demo call a model over the retrieved chunks. With no key it falls back to the deterministic answerer.

To install this on GitHub, follow `SETUP.md`. The App registration, Stripe, Neon, and Vercel steps are manual.
