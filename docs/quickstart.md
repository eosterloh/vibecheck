# Quickstart: zero to a gated PR in 2 minutes

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/). No API key is needed to run the offline path.

## Part 1: Try it locally on the demo app (90 seconds)

```bash
git clone https://github.com/eosterloh/vibecheck.git
cd vibecheck
uv sync
```

Start the Parcelpath demo RAG app on port `8851` and wait until `/health` responds:

```bash
uv run python -m rag_app --port 8851 > /tmp/parcelpath-good.log 2>&1 &
GOOD_PID=$!
until curl -fsS http://127.0.0.1:8851/health >/dev/null; do sleep 0.2; done
```

Generate a 40-case eval suite from the docs and 6 real user questions, validate it, and freeze a 3-run baseline:

```bash
uv run evalbot init \
  --url http://127.0.0.1:8851/ask \
  --docs demos/rag_app/docs \
  --seeds demos/seeds.txt \
  --n 40 \
  --seed 7 \
  --force

uv run evalbot validate
uv run evalbot baseline
```

Now run a degraded build (prompt drops the grounding instruction) on port `8852` and gate it against the baseline:

```bash
PROMPT=degraded uv run python -m rag_app --port 8852 > /tmp/parcelpath-bad.log 2>&1 &
BAD_PID=$!
until curl -fsS http://127.0.0.1:8852/health >/dev/null; do sleep 0.2; done

uv run evalbot check --target-url http://127.0.0.1:8852/ask
# Exits 1: FAIL - 1 real regression: faithfulness
```

Test a clean build (exits 0) and clean up the background servers:

```bash
uv run evalbot check --target-url http://127.0.0.1:8851/ask
kill "$GOOD_PID" "$BAD_PID"
```

Exit codes: `0` pass, `1` fail, `2` warn (only when `--fail-on warn` is passed), `3` infra error (never a pass).

## Part 2: Point it at your own endpoint

Replace the URL, docs folder, and optional auth header (`${ENV}` placeholders are resolved in memory only, never written to `.evals/suite.yaml`):

```bash
evalbot probe --url https://your-app.example/ask \
  -H 'Authorization: Bearer ${APP_TOKEN}' \
  --body '{"question": "{{input}}"}'

evalbot init --url https://your-app.example/ask \
  -H 'Authorization: Bearer ${APP_TOKEN}' \
  --docs ./docs \
  --seeds ./user-questions.txt \
  --n 40

evalbot baseline
```

Commit `.evals/suite.yaml` and `.evals/baseline.json` to your repository.

To use LLM judges instead of the offline heuristic, export any one of `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or `OPENROUTER_API_KEY`.

## Part 3: Gate every pull request

Pick the integration that matches your setup:

1. **GitHub Action (no App install, fastest):** add `.github/workflows/vibecheck.yml` calling `uses: eosterloh/vibecheck@v0.1.0`. See [docs/actions.md](docs/actions.md).
2. **GitHub App (hosted PR automation):** install [evalbot-eosterloh](https://github.com/apps/evalbot-eosterloh/installations/new) on your repo.
3. **Private endpoint with `evalhost`:** use `uses: eosterloh/vibecheck/host/action@v0.1.0`. See [docs/action-mode.md](docs/action-mode.md).
4. **Existing custom eval suite:** upload `external-results/v1` JSON via `uses: eosterloh/vibecheck/host/action/ingest@v0.1.0`. See [docs/ingest.md](docs/ingest.md).

## Part 4: Migrating from OpenAI Evals

Test the importer on the included sample export:

```bash
uv run evalbot import-openai \
  --from-file demos/openai_export_sample.json \
  --out .evals/migrated.yaml
uv run evalbot validate .evals/migrated.yaml
uv run evalbot run --suite .evals/migrated.yaml --judge offline
```

This writes `.evals/migrated.yaml` and `.evals/MIGRATION_REPORT.md`, and replays recorded outputs offline via `replay: fallback`. Pass `--allow-python` to opt into sandboxed Python graders.
