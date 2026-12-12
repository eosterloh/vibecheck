# Launch drafts (vibecheck)

Ready-to-post copy for launch. Fill in `<DASHBOARD_URL>` and `<DEMO_REPO_URL>` once the Vercel dashboard and demo repository are live. All numbers come from verified local runs of `demos/acceptance.py` and `evalbot calibrate --check` in this repo.

---

## X thread (6 posts)

### 1/6
I built vibecheck, an eval gate for LLM pull requests. Point it at an HTTP endpoint and a folder of docs. It writes `.evals/suite.yaml`, measures your baseline noise across 3 runs, and fails PRs only when a quality drop beats the noise floor.

<DASHBOARD_URL>

### 2/6
Most LLM eval checks lose trust because they fail on sampling noise. vibecheck pairs PR cases against the 3-run baseline mean, runs a 2,000-resample paired bootstrap (Bonferroni), and fails only when the drop beats 0.03 and 2x sigma with the 95% CI below zero.

### 3/6
Latency p95 is warn-only: it warns only when p95 rises by >20% and >200 ms with the ratio CI above 1. Missing gated metrics, suite-hash edits, or offline-vs-LLM judge mismatches exit 3 (infra error), never a silent pass.

### 4/6
Verified on a 40-case RAG app (generated in 1.0s):
- top_k=1: blocked context_recall (0.875->0.736)
- degraded prompt: blocked faithfulness (1.000->0.702)
- small model: blocked correctness (0.708->0.431)
- +500 ms: latency warn (61->567 ms)
- no-op PR: 0/10 false positives

### 5/6
No SDK required, and zero API keys needed to try the offline path (calibrated on 40 labelled cases: faithfulness kappa 0.66, correctness kappa 0.86, 30/30 injected corruptions caught). Set OpenAI, Gemini, Anthropic, or OpenRouter keys when you want LLM judges.

### 6/6
You can use it three ways:
1. GitHub App: https://github.com/apps/evalbot-eosterloh/installations/new
2. Standalone GitHub Action (`uses: eosterloh/vibecheck@v0.1.0`)
3. Local CLI (`evalbot`) + OpenAI Evals importer (`evalbot import-openai`)

Repo: https://github.com/eosterloh/vibecheck
Demo PRs: <DEMO_REPO_URL>

---

## Single short X post

I built vibecheck: eval CI that gates LLM PRs on real regressions and ignores noise (paired bootstrap, 3-run noise floor, warn-only p95 latency). 0/10 false positives on no-op PRs; blocks prompt, retrieval, and model drops. CLI + GitHub Action: <DASHBOARD_URL>

---

## Show HN

### Title
Show HN: vibecheck - Eval CI that gates LLM pull requests on paired bootstrap stats

### Body
Hi HN,

I built vibecheck (CLI: `evalbot`, engine: `evalcore`) because every team I talked to building RAG or LLM endpoints ran into the same problem: writing an eval harness from scratch takes days, and naive mean-score thresholds fail on random sampling noise until everyone ignores CI.

How it works:

1. `evalbot init` reads your docs (md, txt, html, pdf) plus a handful of real user questions, probes your HTTP endpoint once to infer answer and context JSONPaths, and writes a plain-YAML `.evals/suite.yaml` (30 to 60 cases covering factual, multi-hop, seed paraphrases, and out-of-scope refusals). No SDK or instrumentation is needed.
2. `evalbot baseline` runs the suite 3 times against `main` and measures two noise components per metric: run-to-run SD and judge self-disagreement.
3. `evalbot check` runs the PR build, pairs per-case deltas against the baseline mean, and runs a 2,000-resample paired bootstrap with Bonferroni correction across gated metrics. A metric fails only when the drop exceeds both `min_effect` (0.03) and twice the measured noise floor, and the 95% CI sits entirely below zero. Borderline runs auto-rerun once before deciding.
4. Latency p95 is warn-only by default (warns when p95 grows by >20% and >200 ms with ratio CI > 1). Missing gated metrics, suite-hash changes, or offline-vs-LLM judge mismatches exit 3 (infra error) instead of passing silently.

What we verified in the repo (`uv run python demos/acceptance.py`, 40-case Parcelpath RAG app, offline heuristic judge):
- `TOP_K=1`: blocked on `context_recall` (0.875 to 0.736, delta -0.139)
- `PROMPT=degraded`: blocked on `faithfulness` (1.000 to 0.702, delta -0.298)
- `MODEL=small`: blocked on `correctness` (0.708 to 0.431, delta -0.278)
- `SLEEP_MS=500`: latency warning (p95 61 ms to 567 ms, +826%) with zero gated quality failures
- No-op PR repeated 10 times: 0 non-pass in 10 repeats

The offline judge is calibrated on 40 hand-labelled cases (`core/calibration/labels.jsonl`): faithfulness Cohen's kappa 0.66, correctness kappa 0.86, refusal kappa 1.00, and 30/30 injected corruptions detected. When you set `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or `OPENROUTER_API_KEY`, it uses LiteLLM judges and caches results in SQLite.

There is also an OpenAI Evals importer (`evalbot import-openai --from-file ...` or `--eval-id ...`) that converts `string_check`, `text_similarity`, `label_model`, `score_model`, `multi`, and opt-in sandboxed `python` graders into `.evals/suite.yaml` plus `MIGRATION_REPORT.md`, and an external-results ingest schema (`external-results/v1`) if you already run your own eval script.

You can try the local demo with zero API keys in about 2 minutes, use the standalone GitHub Action (`uses: eosterloh/vibecheck@v0.1.0`), or install the hosted GitHub App.

- Landing page and dashboard: <DASHBOARD_URL>
- Repo: https://github.com/eosterloh/vibecheck
- Demo repo with pass / blocked / latency-warn PRs: <DEMO_REPO_URL>

Happy to answer questions on the statistical gate, judge calibration, or failure modes we hit while building this.

---

## Outreach DMs (under 90 words each)

### 1. RAG app builders

Hey <NAME>, saw what you're building with <PRODUCT>. I built an open-source eval gate called vibecheck (`evalbot`) for RAG endpoints. Point it at your docs folder and HTTP `/ask` route: it generates a 40-case YAML suite, runs a 3-run baseline to measure noise, and blocks PRs only when faithfulness, correctness, refusal, or context recall drops past the paired-bootstrap noise floor (0/10 false positives on no-op PRs). No SDK needed. Want to try the 2-minute local demo or GitHub Action? <DASHBOARD_URL>

### 2. Agent builders

Hey <NAME>, saw your post on <AGENT_APP>. I built vibecheck, an eval CI gate for LLM apps and agents. If you already have an eval script, you can post an `external-results/v1` JSON file from GitHub Actions and get paired-bootstrap regression gating, sticky PR scorecards, hard-fail checks (like secret leaks > 0), and warn-only p95 latency tracking without noisy pass/fail thresholds. Free tier covers 50 PR runs/month, and the CLI/Action are Apache-2.0. Worth a quick look? <DASHBOARD_URL>

### 3. Teams already using OpenAI Evals

Hey <NAME>, noticed your team uses OpenAI Evals. I built an importer in vibecheck (`evalbot import-openai`) that converts OpenAI Evals exports or API evals (`string_check`, `text_similarity`, `label_model`, `score_model`, `multi`, and opt-in sandboxed `python` graders) into a git-reviewed `.evals/suite.yaml` plus `MIGRATION_REPORT.md` so nothing is silently dropped. Prompt-only evals replay recorded outputs offline or run against any LiteLLM model, with paired-bootstrap PR gating in GitHub Actions. Happy to run it on a sample export if helpful: <DASHBOARD_URL>
