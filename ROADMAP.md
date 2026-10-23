# Roadmap

Code identifiers stay `evalcore`, `evalbot`, and `evalhost`. The product name in the dashboard is provisional.

## Built

**Engine**

- `evalbot init` writes `.evals/suite.yaml` from docs and seed questions. `baseline` / `check` / `compare` gate a pull request against a window of baseline runs.
- Paired bootstrap, noise floor (2·σ), Bonferroni intervals, latency p95 (+20% and +200 ms). A drop inside the noise is a pass. Missing data is an infra error, exit 3.
- jev is off unless the suite sets `decider: jev` or `EVALBOT_JEV=1`. It cannot raise the overall verdict above the worst metric, and a significant stats fail moves only when its confidence clears `jev_override_confidence` (default 0.9).
- OpenAI Evals importer (`evalbot import-openai`) and judge calibration (`evalbot calibrate`).
- Budget cap: stratified case sampling when a run would exceed the plan budget. Plan limits: Free 50 pull-request runs / $5, Team 500 / $100, Scale 5000 / $1000.

**Host and dashboard**

- Webhook receiver, idempotent queue, sticky `evalbot-scorecard` comment, check run `evalbot`. `/rerun` and `/accept`.
- Action mode (`host/action/action.yml`) for private endpoints: the runner executes the suite and posts a `RunResult` to `POST /action/result`.
- Dashboard (`web/`): setup inbox, run history, case drill-down, GitHub OAuth, AES-256-GCM secrets (`SECRET_BOX_KEY`). Local file store until `DATABASE_URL` is set.
- Stripe checkout and `POST /stripe/webhook` in test mode. The webhook sets the plan from metadata. No card data is stored. Live mode is not wired up as a default.
- External results ingest: `POST /ingest/results`, schema `external-results/v1`, per-repo hashed tokens, composite action `host/action/ingest/action.yml`. See [docs/ingest.md](docs/ingest.md).
- Deploy config: `Dockerfile` and `fly.toml`, `GET /health`. Nothing has been deployed.

**CI on this repo**

`.github/workflows/ci.yml` runs ruff, mypy, non-live pytest, offline calibration `--check`, `demos/acceptance.py --quick`, vitest, and `next build`.

## Before go-live

These stay undone until Erick says to do them. Commands are in [SETUP.md](SETUP.md). Do not deploy, install the App, merge the stack, or switch Stripe to live mode without that approval.

- GitHub App `evalbot-eosterloh` (App ID `5424942`) is registered and not installed. Webhook URL is unset because the host is not deployed.
- Deploy the host (Fly volume + `fly deploy`, or the Docker image). Confirm `GET /health`. Then set the App webhook to `https://<host>/webhook` and install the App.
- Publish the dashboard (Vercel + Neon) and the GitHub OAuth callback.
- Create Stripe products in test mode and watch one test-mode webhook set a plan. Leave live keys unset.
- Merge the stacked pull requests onto `main` after CI is green on a run started from a user account (see SETUP.md section 1). Agent pushes do not start Actions by themselves.
- Mint an ingest token for `eosterloh/familiar` on the deployed host and store it as `EVALHOST_INGEST_TOKEN` in that repo. Point its eval job at `host/action/ingest`.

## After launch

### Phase 1 — a stranger can install it

- Public App install on a repository the installer does not already control.
- Demo repository with three pull requests: pass, blocked regression, latency warning.
- README badge taken from a real check, not a fixture.
- OpenAI importer published for other people to run, and one real export carried through the migration pull request.

### Phase 2 — production signal

- Seed cases from production traces.
- Flaky-case detection on the baseline window.
- Slack alert when a check fails.

### Phase 3 — agent suites

- Tool-call assertions.
- Per-step latency.
- Cost and latency budgets as gates.
- Model-swap advisor.

### Phase 4 — more places to run

- GitLab.
- Importers beyond OpenAI Evals.

## Stop if

- Fewer than 20 installs, or fewer than 30% of installs reach a first pull-request comment.
- More than half of generated tests are dropped, or judge κ drops below 0.5.
- No paying customer and no committed pilot.
