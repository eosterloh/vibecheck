# vibecheck: eval CI that gates real regressions

vibecheck (provisional name) is eval CI for LLM apps. Point it at an HTTP endpoint and a folder of docs.
It writes an eval suite, runs it, and fails a PR only when a quality drop is larger than the measured noise.
You don't need an SDK or any eval code.

This repo is the week-1 slice from the plan: the core engine and the OpenAI Evals importer, run from a CLI.
There's no GitHub App, database or dashboard yet (see [What's not here yet](#whats-not-here-yet)).
Code uses neutral identifiers: the package is `evalcore`, the CLI is `evalbot`, and suites live in `.evals/`.

## What it does

- **`evalbot init`** reads your docs (md, txt, html, pdf) plus a few real user questions. It writes
  `.evals/suite.yaml`: 30 to 60 cases mixing answerable questions with a reference answer, paraphrases of
  your seeds, two-part questions that need facts from two different doc sections, and out-of-scope
  questions the app should decline.
- **`evalbot baseline`** runs the suite 3 times against `main`. It stores per-case scores and two noise
  numbers per metric: run-to-run SD and judge self-disagreement.
- **`evalbot check`** (or `run` + `compare`) runs the suite against a PR build and gates it with a
  paired bootstrap over per-case deltas. A metric fails only when the drop exceeds both the minimum
  effect (0.03) and twice the noise floor, and the 95% CI sits entirely below zero. If the result is
  borderline, `check` reruns once before deciding.
- **`evalbot import-openai`** converts OpenAI Evals (live API or an exported JSON file) into a suite
  plus `MIGRATION_REPORT.md`. Prompt-only evals keep running as a `model_prompt` target.

Metrics: `faithfulness`, `correctness`, `refusal` (gated by default), `context_recall` (gated when the
endpoint returns its retrieved contexts), `assertions`, `latency` (p95; warn-only) and any custom graders
brought in by the importer.

Exit codes: `0` pass, `1` fail, `2` warn (with `--fail-on warn`), `3` infra error.

## Quickstart (no API keys needed)

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync

# Start the demo app: a small RAG docs assistant for "Parcelpath", a fictional shipping API
uv run python -m rag_app --port 8851 &

# Generate a suite from its docs and six real user questions.
# init probes the endpoint once to find the answer / contexts JSONPaths.
uv run evalbot init --url http://127.0.0.1:8851/ask --docs demos/rag_app/docs \
  --seeds demos/seeds.txt --n 40 --seed 7

# Freeze a baseline (3 runs), then gate a broken build against it
uv run evalbot baseline
PROMPT=degraded uv run python -m rag_app --port 8852 &
uv run evalbot check --target-url http://127.0.0.1:8852/ask
```

To run the full acceptance check, use `demos/acceptance.py`. It starts one server per broken variant in
`demos/broken_variants.yaml`, builds the suite and baseline, gates every variant, and repeats the no-op
variant 10 times to measure false positives:

```bash
uv run python demos/acceptance.py          # full: no-op repeated 10x
uv run python demos/acceptance.py --quick  # CI: no-op repeated 3x
```

It writes `demo_out/ACCEPTANCE.md` and one scorecard JSON per variant under `demo_out/scorecards/`.

## Commands

| Command | What it does |
|---|---|
| `evalbot probe --url ... [-H 'Authorization: Bearer ${KEY}'] [--body ...]` | Call the endpoint once and suggest JSONPaths for the answer, contexts and doc ids |
| `evalbot init --url ... --docs ... [--seeds ...] [--n 40] [--seed 7]` | Generate `.evals/suite.yaml` from docs and seed questions |
| `evalbot validate [suite.yaml] [--schema-out schema.json]` | Schema-check a suite and warn about weak spots (few cases, no refusal cases, unset env vars) |
| `evalbot run [--target-url ...] [--runs N] [--judge ...]` | Run the suite and write RunResult JSON |
| `evalbot baseline [--runs 3]` | Store runs and noise stats in `.evals/baseline.json` |
| `evalbot compare --run pr.json [--run pr2.json] [--format table\|md\|json] [--fail-on fail\|warn]` | Gate PR runs against the baseline and print the scorecard |
| `evalbot check [--target-url ...] [--out scorecard.md]` | Run, gate, and rerun once when borderline |
| `evalbot accept --run main.json` | Roll a `main` run into the baseline window (refuses if the suite changed) |
| `evalbot import-openai --from-file evals.json \| --eval-id ID \| --all [--include-runs] [--allow-python]` | Convert OpenAI Evals to a suite and a migration report |
| `evalbot calibrate [--judge offline\|default]` | Score `core/calibration/labels.jsonl` and write the κ / injection report |

## Suite format

`.evals/suite.yaml` is meant to be reviewed in a PR diff. Headers can use `${ENV}` placeholders. These are
resolved in memory at call time and never written back to disk.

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
    sources: [{ doc: billing.md, lines: [12, 18] }]
  - id: oos-weather
    input: What's the weather in Oslo?
    expect: refuse
```

Run `evalbot schema` to print the full JSON schema.

## How the gate decides

The gate follows the plan's "stats in, jev decides" rule.

1. **Stats.** For each metric the gate pairs cases between the PR run and the baseline mean and
   bootstraps the mean delta (2,000 resamples). It applies a Bonferroni correction across the gated
   metrics. The threshold is `max(min_effect, 2·sqrt(run_sd² + judge_sd²))`.
   - **fail**: the delta is past the threshold and the whole CI is below zero.
   - **warn**: the CI is below zero but the drop is smaller than the threshold, or the CI crosses zero
     while the drop is larger than the minimum effect.
   - Latency warns only when p95 grows by more than 20% and by more than 200 ms.
2. **jev.** When `OPENROUTER_API_KEY` is set, the stats, per-case deltas and flaky-case history go to
   `typesafe/jev-router` on OpenRouter for the final verdict. jev can't fail a warn-only metric. When
   it overrides the stats verdict, the scorecard says so. Without the key, the stats rule decides and
   the scorecard notes that.

The markdown scorecard (`--format md`) is the PR comment. It shows baseline, PR, delta, CI, noise floor
and verdict per metric, then the cases that moved most, each with the judge's reasoning.

## Judges: offline by default, LLM when a key is set

LLM calls go through LiteLLM. The judge model is picked from whichever key is present:

| Key | Default judge | Strict judge |
|---|---|---|
| `OPENAI_API_KEY` | `openai/gpt-4.1-mini` | `openai/gpt-4.1` |
| `GEMINI_API_KEY` | `gemini-2.5-flash-lite` | `gemini-2.5-pro` |
| `ANTHROPIC_API_KEY` | `anthropic/claude-3-5-haiku-latest` | `anthropic/claude-sonnet-4-5` |
| `OPENROUTER_API_KEY` | `openrouter/google/gemini-2.5-flash-lite` | `openrouter/openai/gpt-4.1` |

To pin a model, set `EVALCORE_JUDGE_MODEL`. With no key at all, every LLM judge falls back to a
deterministic heuristic judge (`--judge offline`):

- faithfulness: claim-level term and number coverage against the retrieved contexts
- correctness: key-term recall against the reference, with contradiction checks
- refusal: a refusal-phrase classifier

The offline judge is what the tests, CI and the demo use. It meets the plan's calibration targets on the
40 labelled cases (see `core/calibration/REPORT.md`):

| Metric | Cohen's κ | Target |
|---|---:|---:|
| faithfulness | 0.66 | ≥ 0.6 |
| correctness | 0.86 | ≥ 0.6 |
| refusal | 1.00 | n/a |
| injected corruptions detected | 30/30 | ≥ 90% |

Judge prompts live in `core/judge_prompts/v1/`. Judge results are cached in SQLite under `.evals/.cache/`,
keyed by prompt version, model, input, answer and contexts. To record LLM calls to a cassette and replay
them in CI, set `EVALCORE_CASSETTE=path.json` and `EVALCORE_CASSETTE_MODE=record|replay`.

## Secrets

Nothing is required to run the tests, the demo or the acceptance check. Optional keys:

| Variable | Used for |
|---|---|
| `OPENAI_API_KEY` / `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` / `OPENROUTER_API_KEY` | LLM judges and LLM test generation (`init --backend llm`) |
| `OPENROUTER_API_KEY` | jev as the final gate decider |
| `EVALCORE_JUDGE_MODEL` | Pin a specific LiteLLM model for judging |
| `OPENAI_API_KEY` | `import-openai --eval-id/--all` against the live Evals API (used in-process, never stored) |
| anything in `${...}` in `target.headers` | Your endpoint's own auth |

## Development

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest -q             # non-live tests; live LLM tests are marked `live` and skipped
```

CI (`.github/workflows/ci.yml`) runs those three plus `demos/acceptance.py --quick`.

```
core/evalcore/
  models.py, suite_io.py     suite / run / gate models, YAML I/O, JSON schema
  adapters/                  http (JSONPath mapping, SSE/NDJSON, retries), model_prompt, probe
  generate/                  doc loading + chunking, synthesis, seed paraphrase + out-of-scope, filtering
  judges/                    faithfulness, correctness, refusal, assertions, similarity, sandbox, graders
  metrics/                   context_recall, latency
  stats/                     bootstrap, noise, gate (stats rule), jev (final decider)
  importers/                 OpenAI Evals → suite + MIGRATION_REPORT.md
  runner.py, cache.py, report.py, calibration.py, cli.py
core/judge_prompts/v1/       judge prompt templates
core/calibration/            labels.jsonl, calibrate.py, REPORT.md
core/tests/                  unit, property (hypothesis), golden, cassette tests
demos/rag_app/               FastAPI docs assistant over 8 Parcelpath docs (offline answerer)
demos/broken_variants.yaml   TOP_K=1, degraded prompt, small model, +500 ms, no-op
demos/acceptance.py          end-to-end acceptance run
```

## What's not here yet

These are in weeks 2 to 4 of the plan and out of scope for this slice:

- GitHub App, webhooks, the setup agent that finds the endpoint and opens a setup PR, sticky PR
  comments and check runs, `/rerun` and `/accept` slash commands, preview-URL detection
- Dashboard (Next.js, Neon), encrypted secrets, SSRF guard, Stripe billing, budget caps
- Publishing the importer to PyPI

Defaults I picked where the plan left things open:

- The demo app's "LLM" is an extractive answerer with simulated noise, so the demo runs without keys.
- Ragas is an optional extra (`uv sync --package evalcore --extra ragas`, then `init --backend ragas`).
  The default generator is built in and works offline.
- `check` and `accept` aren't in the plan's CLI table. They cover the run-gate-rerun loop and the
  rolling baseline from `main`.
