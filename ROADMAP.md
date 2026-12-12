# Roadmap

Provisional product name: **vibecheck**. Code identifiers stay `evalcore` (Python module), `evalbot` (PyPI package & CLI), and `evalhost` (webhook host).

## Built

**Engine (`core/`)**

- `evalbot init` writes `.evals/suite.yaml` from docs and seed questions. `baseline`, `check`, `compare`, and `accept` gate pull requests against a rolling 3-run baseline window.
- Paired bootstrap (2,000 resamples), measured noise floor (`2 * sigma`), Bonferroni-corrected 95% CIs, warn-only latency p95 (`>20%` and `>200 ms`). Sampling noise passes; missing or incomparable data is an infra error (exit 3).
- Optional jev decider (`gate.decider: jev` or `EVALBOT_JEV=1`). Cannot raise overall verdict above worst metric or clear an infra error.
- OpenAI Evals importer (`evalbot import-openai`) with verified sample export (`demos/openai_export_sample.json`) and end-to-end offline replay test.
- Judge calibration (`evalbot calibrate --check`): offline heuristic meets all targets on 40 labelled cases (faithfulness kappa 0.66, correctness kappa 0.86, refusal kappa 1.00, 30/30 injected corruptions detected).
- Full acceptance matrix (`demos/acceptance.py`): blocks `top_k=1`, degraded prompt, and small model; warns on +500 ms latency; 0/10 false positives on repeated no-op PRs.
- Budget cap with stratified sampling. Plan limits: Free $0 (50 PR runs / $5), Team $49 (500 / $100), Scale $199 (5000 / $1000).

**Host, Actions, and Dashboard (`host/`, `web/`, `action.yml`)**

- Webhook receiver, idempotent SQLite queue, sticky `evalbot-scorecard` comment, `evalbot` check run, `/rerun` and `/accept`.
- Three composite GitHub Actions: standalone PR gate (`action.yml`, no host/App install needed), private-endpoint Action mode (`host/action/action.yml`), and external results ingest (`host/action/ingest/action.yml`, schema `external-results/v1`).
- Vercel-ready Next.js landing page and dashboard (`web/`): deploys cleanly with Root Directory = `web` and zero env vars (`/` static, `/tmp` fallback on read-only serverless FS, clean unconfigured notices on `/login` and `/app`). Polished landing page with real acceptance scorecards, 2-minute quickstart, pricing, and CTAs.
- GitHub OAuth, Neon Drizzle schema, AES-256-GCM secrets (`SECRET_BOX_KEY`), and Stripe test-mode checkout + webhook handler.
- Deploy config (`Dockerfile`, `fly.toml`, `GET /health`).

**Phase 1 launch prep (code complete on `phase1-launch`)**

- PyPI packaging ready as `evalbot` (verified HTTP 404 / available on PyPI; `evalcore` and `vibecheck` are taken), tag-only `.github/workflows/release.yml`, and [docs/RELEASE.md](docs/RELEASE.md).
- Standalone demo repo template under `demo-repo/` (Parcelpath app, `.evals/` suite + baseline, workflow) + `scripts/make_demo_repo.sh` to create `eosterloh/vibecheck-demo` and open the three demo PRs (pass, blocked regression, latency warning).
- Rewritten 2-minute onboarding docs (`README.md`, `docs/quickstart.md`, `docs/actions.md`, `docs/action-mode.md`) verified from a fresh clone.
- Launch drafts ready in [docs/LAUNCH_DRAFTS.md](docs/LAUNCH_DRAFTS.md).
- Earlier feature PRs (#2 through #6) are merged on `main`.

## Remaining human steps (ordered, minimal)

Full commands are in [SETUP.md](SETUP.md) and [docs/RELEASE.md](docs/RELEASE.md). None of these are run automatically.

1. Merge the Phase 1 PR to `main` and confirm GitHub Actions `ci` is green.
2. Deploy `web/` to Vercel (Root Directory = `web`; zero env vars required for the public landing page).
3. Deploy `evalhost` (Fly with volume or Docker), confirm `GET /health`, set the webhook URL on GitHub App `evalbot-eosterloh` (App ID `5424942`), and install the App.
4. Add PyPI Trusted Publisher for `evalbot` and push tag `v0.1.0` to publish `evalbot` and cut the GitHub Release.
5. Run `./scripts/make_demo_repo.sh` to publish `eosterloh/vibecheck-demo` with the three demo pull requests.
6. Wire up Neon (`DATABASE_URL`), GitHub OAuth, `SECRET_BOX_KEY`, `EVALHOST_URL`, Stripe test-mode products/webhook, and an ingest token for `eosterloh/familiar`.
7. Paste the live dashboard and demo repo URLs into [docs/LAUNCH_DRAFTS.md](docs/LAUNCH_DRAFTS.md) and share with initial users.

## After Phase 1

### Phase 2 - production signal

- Seed cases from production traces.
- Flaky-case detection on the baseline window.
- Slack alert when a check fails.

### Phase 3 - agent suites

- Tool-call assertions.
- Per-step latency.
- Cost and latency budgets as gates.
- Model-swap advisor.

### Phase 4 - more places to run

- GitLab.
- Importers beyond OpenAI Evals.

## Stop if

- Fewer than 20 installs, or fewer than 30% of installs reach a first pull-request comment.
- More than half of generated tests are dropped, or judge kappa drops below 0.5.
- No paying customer and no committed pilot.
