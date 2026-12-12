# vibecheck

Eval CI that gates real regressions on LLM pull requests.

Point vibecheck at an HTTP endpoint and a folder of docs. It writes an eval suite (`.evals/suite.yaml`), freezes a 3-run baseline to measure noise, and posts a sticky scorecard comment plus a check run on every pull request. Real drops block the PR; sampling noise passes. No SDK or eval code required.

Provisional product name: **vibecheck**. Code identifiers: Python package `evalcore`, PyPI distribution & CLI `evalbot`, GitHub App host `evalhost`, suite folder `.evals/`.

## Three ways to start in 2 minutes

1. **Install the GitHub App** (hosted PR automation): [Install `evalbot-eosterloh`](https://github.com/apps/evalbot-eosterloh/installations/new).
2. **Run locally in 2 minutes** (zero API keys needed): follow the quickstart below or [docs/quickstart.md](docs/quickstart.md).
3. **Use the GitHub Action (no App install)**: add `uses: eosterloh/vibecheck@v0.1.0` to `.github/workflows/` (see [docs/actions.md](docs/actions.md) and [docs/action-mode.md](docs/action-mode.md)).

## 2-minute local quickstart (no API keys needed)

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/eosterloh/vibecheck.git
cd vibecheck
uv sync

# 1. Start the Parcelpath demo RAG app (offline deterministic answerer by default)
uv run python -m rag_app --port 8851 &
GOOD_PID=$!

# 2. Generate a 40-case suite from docs + 6 seed questions (probes /ask for JSONPaths)
uv run evalbot init --url http://127.0.0.1:8851/ask \
  --docs demos/rag_app/docs --seeds demos/seeds.txt --n 40 --seed 7

# 3. Validate the suite and freeze a 3-run baseline on main
uv run evalbot validate
uv run evalbot baseline

# 4. Gate a degraded prompt build against the baseline (exits 1: real faithfulness regression)
PROMPT=degraded uv run python -m rag_app --port 8852 &
BAD_PID=$!
uv run evalbot check --target-url http://127.0.0.1:8852/ask

# Clean up demo servers
kill "$GOOD_PID" "$BAD_PID"
```

Want to see all 5 variants (`top_k=1`, degraded prompt, small model, +500 ms latency, and repeated no-op PRs) in one command?

```bash
uv run python demos/acceptance.py          # full: no-op repeated 10x (0/10 false positives)
uv run python demos/acceptance.py --quick  # CI: no-op repeated 3x
```

It writes `demo_out/ACCEPTANCE.md` and one scorecard JSON + Markdown per variant under `demo_out/scorecards/`.

## Use without cloning

Once `evalbot` is published to PyPI (see [docs/RELEASE.md](docs/RELEASE.md)):

```bash
uvx evalbot --help
```

Right now, directly from GitHub:

```bash
uvx --from "git+https://github.com/eosterloh/vibecheck.git#subdirectory=core" evalbot --help
```

## Gate pull requests with GitHub Actions (no App install)

```yaml
name: vibecheck
on: [pull_request]

permissions:
  contents: read
  pull-requests: write

jobs:
  eval:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Start preview or local endpoint
        run: ./scripts/start-preview.sh
      - uses: eosterloh/vibecheck@v0.1.0
        with:
          suite: .evals/suite.yaml
          baseline: .evals/baseline.json
          target_url: http://127.0.0.1:8851/ask
```

See [docs/actions.md](docs/actions.md) for all three Action modes: standalone PR gate (`action.yml`), private-endpoint upload to `evalhost` (`host/action`), and external results ingest (`host/action/ingest`).

## Migrate from OpenAI Evals

Try the importer end to end on the included sample export:

```bash
uv run evalbot import-openai --from-file demos/openai_export_sample.json --out .evals/migrated.yaml
uv run evalbot validate .evals/migrated.yaml
uv run evalbot run --suite .evals/migrated.yaml --judge offline
```

To pull directly from the OpenAI Evals API (key stays in-process and is never written to disk):

```bash
evalbot import-openai --eval-id eval_... --out .evals/suite.yaml
```

Prompt-only evals run as `kind: model_prompt` (replaying recorded outputs offline via `replay: fallback`), and every grader (mapped, approximated, or unmapped) is documented in `MIGRATION_REPORT.md`. See [docs/migration.md](docs/migration.md).

## Commands

| Command | What it does |
|---|---|
| `evalbot probe --url ... [-H 'Authorization: Bearer ${KEY}'] [--body ...]` | Call the endpoint once and suggest JSONPaths for answer, contexts, and doc ids |
| `evalbot init --url ... --docs ... [--seeds ...] [--n 40] [--seed 7]` | Generate `.evals/suite.yaml` from docs and seed questions |
| `evalbot validate [suite.yaml] [--schema-out schema.json]` | Schema-check a suite and catch literal secrets or weak spots |
| `evalbot run [--target-url ...] [--runs N] [--judge ...]` | Run the suite and write RunResult JSON |
| `evalbot baseline [--runs 3]` | Run N times on main and store runs + noise stats in `.evals/baseline.json` |
| `evalbot compare --run pr.json [--format table\|md\|json] [--fail-on fail\|warn]` | Gate PR runs against the baseline and print the scorecard |
| `evalbot check [--target-url ...] [--out scorecard.md]` | Run, gate, and auto-rerun once when borderline |
| `evalbot accept --run main.json` | Roll a `main` run into the baseline window (refuses if the suite changed) |
| `evalbot import-openai --from-file evals.json \| --eval-id ID \| --all [--allow-python]` | Convert OpenAI Evals into `suite.yaml` + `MIGRATION_REPORT.md` |
| `evalbot calibrate [--judge offline\|default] [--check]` | Score `core/calibration/labels.jsonl` and report kappa / injection detection |
| `evalbot schema` | Print the JSON Schema for `suite.yaml` |

Exit codes: `0` pass, `1` fail, `2` warn (when `--fail-on warn` is set), `3` infra error (never a pass).

## How the gate decides

1. **Stats rule.** Pairs cases between the PR run and baseline mean, then runs a paired bootstrap (2,000 resamples) with Bonferroni correction across gated metrics. The fail threshold is `max(min_effect, 2 * sqrt(run_sd^2 + judge_sd^2))` with `min_effect = 0.03`.
   - **fail**: drop exceeds the threshold and the entire 95% CI sits below zero.
   - **warn**: entire CI is below zero but the drop is smaller than the threshold. A CI crossing zero passes as noise. If the CI straddles the fail threshold, `check` auto-reruns once before deciding.
   - **latency p95**: warns (warn-only by default) when p95 grows by more than 20% and more than 200 ms with the ratio CI above 1.
   - **infra error (exit 3)**: suite-hash mismatch, missing gated metric, scorer mismatch (offline vs LLM), or >=20% cases dropped by judge errors. Never treated as a pass.
2. **jev (optional).** Off by default unless `gate.decider: jev` or `EVALBOT_JEV=1`. Cannot lift the verdict above the worst metric or clear an infra error; overriding a significant stats fail requires confidence >= `gate.jev_override_confidence` (default `0.9`).

## Suite format

`.evals/suite.yaml` is plain YAML designed for PR diff review. Headers use `${ENV}` placeholders resolved only in memory (`evalbot init -H` and `evalbot validate` reject literal tokens). Body and grader templates render in a sandboxed Jinja environment.

```yaml
version: 1
name: parcelpath-docs
target:
  kind: http
  url: http://127.0.0.1:8851/ask
  headers: { Authorization: "Bearer ${PARCELPATH_KEY}" }
  body_template: '{"question": "{{input}}"}'
  answer_path: $.answer
  contexts_path: $.sources[*].text
metrics: [faithfulness, correctness, refusal, context_recall, latency]
gate: { min_effect: 0.03, gated: [faithfulness, correctness, refusal, context_recall], baseline_runs: 3 }
judge: { model: default, samples: 2, prompts: v1 }
cases:
  - id: refund-window-annual
    input: How long do I have to get a refund on an annual plan?
    expect: answer
    reference: Annual plans can be refunded within 30 days of purchase.
    sources: [docs/billing.md#L1-L12]
  - id: oos-weather
    input: What's the weather in Oslo?
    expect: refuse
```

## Judges: offline by default, LLM when a key is set

LLM calls route through LiteLLM based on whichever API key is set:

| Key | Default judge | Strict judge |
|---|---|---|
| `OPENAI_API_KEY` | `openai/gpt-4.1-mini` | `openai/gpt-4.1` |
| `GEMINI_API_KEY` | `gemini-2.5-flash-lite` | `gemini-2.5-pro` |
| `ANTHROPIC_API_KEY` | `anthropic/claude-3-5-haiku-latest` | `anthropic/claude-sonnet-4-5` |
| `OPENROUTER_API_KEY` | `openrouter/google/gemini-2.5-flash-lite` | `openrouter/openai/gpt-4.1` |

Pin any LiteLLM model with `EVALCORE_JUDGE_MODEL`. With no key set, every judge falls back to deterministic offline heuristics (`--judge offline`). Calibration on `core/calibration/labels.jsonl` (40 labelled cases, 30 injected corruptions):

| Metric | Cohen's kappa | Target |
|---|---:|---:|
| faithfulness | 0.66 | >= 0.6 |
| correctness | 0.86 | >= 0.6 |
| refusal | 1.00 | n/a |
| injected corruptions detected | 30/30 (100%) | >= 90% |

Judge results cache in SQLite under `.evals/.cache/`.

## Architecture and repo layout

```
core/                  evalbot PyPI package (Python module evalcore, CLI evalbot)
host/                  evalhost GitHub App webhook server, worker queue, and actions
web/                   Next.js landing page and dashboard (Vercel-ready with zero env vars)
demos/                 Parcelpath RAG app, broken_variants.yaml, acceptance.py, openai_export_sample.json
demo-repo/             Standalone demo repo template + scripts/make_demo_repo.sh
action.yml             Standalone GitHub Action (uses: eosterloh/vibecheck@<ref>)
schemas/               external-results/v1 JSON Schema
docs/                  Quickstart, Actions, Action mode, Ingest, Gating, Security, Release, Launch
```

## Development

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest -q
uv run evalbot calibrate --labels core/calibration/labels.jsonl --judge offline --samples 1 --check
uv run python demos/acceptance.py --quick
cd web && npm ci && npm test && npm run build
```

Optional Ragas generator extra: `uv sync --package evalbot --extra ragas`, then `evalbot init --backend ragas`.

## Further reading

- [docs/quickstart.md](docs/quickstart.md): zero to a gated PR in 2 minutes
- [docs/actions.md](docs/actions.md): GitHub Actions integration (standalone, private-endpoint, external ingest)
- [docs/action-mode.md](docs/action-mode.md): private-endpoint runner mode against `evalhost`
- [docs/ingest.md](docs/ingest.md): push results from an existing custom eval suite (`external-results/v1`)
- [docs/gating.md](docs/gating.md): statistical gate details
- [docs/security.md](docs/security.md): secrets, SSRF protection, and sandboxing
- [docs/RELEASE.md](docs/RELEASE.md): publishing `evalbot` to PyPI and tagging releases
- [SETUP.md](SETUP.md): deploying `evalhost` and `web/` + registering secrets
- [ROADMAP.md](ROADMAP.md): what is built and what comes next
