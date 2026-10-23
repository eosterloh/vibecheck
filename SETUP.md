# What you do before this can take money or read private repos

Nothing in this repo deploys itself or charges a card. The checks below are the human steps. Each one is a variable the code already reads. Until it is set, the matching command refuses instead of guessing.

The product name in the dashboard copy is provisional. Code identifiers stay `evalcore`, `evalbot`, and `evalhost`.

## 1. GitHub Actions on this repo

The workflow `.github/workflows/ci.yml` is in the repo and GitHub reports it as active. As of this writing the Actions API showed **zero runs**, and `GET /repos/eosterloh/vibecheck/actions/permissions` returned **403 Resource not accessible by integration** for the token this environment uses. Commits on `main` are authored by `Cursor Agent <cursoragent@cursor.com>`.

GitHub does not start workflows from the `GITHUB_TOKEN`, and a GitHub App push starts workflows only when that app has the **workflows** permission. A push from the Cursor agent can land the workflow file and still never queue a run.

Do this once, from your user account:

1. Repo **Settings → Actions → General**. Allow all actions and reusable workflows.
2. Workflow permissions: **Read and write**.
3. For this private repo, **Settings → Billing and plans** and set a spending limit above $0. A $0 limit leaves Actions idle.
4. Confirm the GitHub App (or the token) that pushes to the repo has the **workflows** permission. Without it, later agent pushes still will not start CI.
5. Open the **Actions** tab, choose **ci**, and **Run workflow**. `workflow_dispatch` is on the workflow so this works even when a push did not start a run.
6. A green run is the proof. `ruff`, `mypy`, non-live `pytest`, offline calibration `--check`, the quick acceptance script, and the dashboard `vitest` / `next build` are the jobs.

## 2. GitHub App

The GitHub App `evalbot-eosterloh` (App ID `5424942`) is registered and is not installed. Leave it uninstalled until the host in section 7 is up and `GET /health` returns `{"ok":"true","service":"evalhost"}`. The permissions below are the ones that App should keep.

Permissions, and no more:

| Permission | Access |
|---|---|
| Contents | Read |
| Pull requests | Read and write |
| Checks | Read and write |
| Issues | Read and write |
| Deployments | Read |
| Metadata | Read |

Subscribe to: Pull request, Issue comment, Deployment status, Installation.

- Set the webhook URL to `https://<your-host>/webhook`.
- Generate a webhook secret. Put it in `GITHUB_WEBHOOK_SECRET`.
- Generate a private key. Put the PEM in `GITHUB_APP_PRIVATE_KEY` (newlines as `\n` are accepted). Put the numeric App id in `GITHUB_APP_ID`.
- `evalhost serve` refuses to listen without the webhook secret. It drains the job queue in-process. Set `EVALHOST_WORKER=external` and run `evalhost work` when the worker is a separate process. `MODAL_TOKEN_ID` is optional and is not required for the local worker.

`evalhost permissions` prints the same table.

For a private endpoint the runner cannot reach, use Action mode. Set `EVALHOST_ACTION_TOKEN` to a long random string and add `.github/workflows` that calls `host/action/action.yml`. The host rejects uploads without that token.

Leave `EVALHOST_ALLOW_PRIVATE` unset in production. It exists so local demos can call `127.0.0.1`. Metadata addresses are refused even when it is set.

## 3. Dashboard on Vercel and Neon

Do not point this at production until you mean to.

1. Create a Neon database. Copy the pooled connection string into `DATABASE_URL`.
2. From `web/`: `npx drizzle-kit push` against that database. The schema is `web/src/db/schema.ts` (runs, blocked items, secret blobs).
3. Create a Vercel project from `web/`. Set `DATABASE_URL`. Do not deploy until the variables below are set if you want sign-in.
4. Create a GitHub OAuth app. Callback URL: `https://<dashboard>/api/auth/callback`. Set `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, and `APP_ORIGIN`.
5. Generate the secret box key and set it in both the host and the dashboard:

```bash
python -c "import os,base64; print(base64.b64encode(os.urandom(32)).decode())"
```

`SECRET_BOX_KEY` is that string. It must be 32 bytes after base64 decoding. The host and the dashboard must share it if both decrypt the same blobs.

Until `DATABASE_URL` is set, the dashboard uses a local file under `.dashboard-data/` and still runs.

## 4. Stripe

Prices the code enforces: **Free $0 / 50 pull request runs / $5 judge budget**, **Team $49 / 500 / $100**, **Scale $199 / 5000 / $1000**. Create matching Products and Prices in Stripe test mode. Put the price ids in your own notes; the host does not hard-code Stripe price ids.

- `STRIPE_SECRET_KEY` — test secret key. Without it, checkout raises and no charge is attempted.
- `STRIPE_PRICE_TEAM` and `STRIPE_PRICE_SCALE` — the Stripe price ids for the $49 and $199 plans. Checkout calls `POST /v1/checkout/sessions` and returns Stripe's URL.
- `STRIPE_WEBHOOK_SECRET` — signing secret for `POST /stripe/webhook`.
- On `checkout.session.completed`, metadata must include `plan` (`team` or `scale`) and `repo` (`owner/name`). The webhook updates the plan. It does not store card data.

Use test mode. This repository does not call Stripe during tests.

## 5. Judge and jev keys

- `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or `OPENROUTER_API_KEY` — judges and, for the demo, `ANSWER_BACKEND=llm`.
- jev stays off unless the suite sets `gate.decider: jev` or you export `EVALBOT_JEV=1`. The same OpenRouter key does not silently make jev the decider. jev still cannot outrank the stats gate.
- `EVALBOT_ALLOWED_ENV` — credential names a suite may interpolate. A pull request cannot add itself to this list.
- `EVALBOT_ALLOWED_HOSTS` — host ceiling for HTTP targets.

## 6. Order to go live

Do not deploy, install the App, merge the stacked pull requests, or switch Stripe to live mode until you mean to. The commands in section 7 are the ones to run at that point. They are not run by the agent that added them.

1. Confirm Actions is green (section 1).
2. Run the local end-to-end test: `uv run pytest -q host/tests/test_e2e_flow.py`.
3. The App already exists (`evalbot-eosterloh`, `5424942`). Set `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET`, and `EVALHOST_ACTION_TOKEN`. Leave the App uninstalled.
4. Set `SECRET_BOX_KEY` (section 3).
5. Deploy the host (section 7). Confirm `GET /health`. Set the App webhook to `https://<host>/webhook`. Then install the App on a repository you control.
6. Create the Neon database and the Vercel project for `web/`. Leave them unpublished until OAuth works on a preview URL. Vercel is the dashboard, not the webhook host.
7. Create Stripe products in test mode. Pay with a test card only after you have watched one webhook set the plan. Leave live keys unset.
8. Mint a per-repo ingest token (section 8) for each external suite, starting with `eosterloh/familiar`.

If a step is blocked, the agent opens one comment or issue that says what to reply. It should not open a second one for the same block.

## 7. Deploy the host

`evalhost serve` is a long-lived process. It binds `127.0.0.1` unless you pass `--host` or set `EVALHOST_HOST`. It listens on `$PORT` or `8787`. It exits immediately when `GITHUB_WEBHOOK_SECRET` is unset, including inside Docker. SQLite (baselines, ingest-token hashes, the job queue) lives in `$EVALHOST_STATE_DIR` (default `.evalhost`, file `state.sqlite`).

The image stays running (`auto_stop_machines = "off"` in `fly.toml`) so GitHub can deliver webhooks. The Fly volume is required. A deploy without it fails the mount, and a restart without it drops baselines and token hashes.

### Local

```bash
export GITHUB_APP_ID=5424942
export GITHUB_APP_PRIVATE_KEY="$(cat app.pem)"   # or the PEM with \n newlines
export GITHUB_WEBHOOK_SECRET='…'
export EVALHOST_ACTION_TOKEN='…'                 # long random string; mints ingest tokens
export SECRET_BOX_KEY='…'                        # section 3
export EVALHOST_STATE_DIR=.evalhost
uv run evalhost serve --host 0.0.0.0 --port 8787
curl -fsS http://127.0.0.1:8787/health
```

### Docker

```bash
docker build -t evalhost .
docker run --rm -p 8787:8787 \
  -e GITHUB_APP_ID=5424942 \
  -e GITHUB_APP_PRIVATE_KEY \
  -e GITHUB_WEBHOOK_SECRET \
  -e EVALHOST_ACTION_TOKEN \
  -e SECRET_BOX_KEY \
  -v evalhost-data:/var/lib/evalhost \
  evalhost
curl -fsS http://127.0.0.1:8787/health
```

The image sets `EVALHOST_HOST=0.0.0.0`, `PORT=8787`, `EVALHOST_STATE_DIR=/var/lib/evalhost`, and `EVALHOST_WORKER=inline`. CI does not build or publish it.

### Fly

Rename `app` in `fly.toml` if `evalhost` is taken. Create the app and the volume before `fly deploy`.

```bash
fly apps create evalhost
fly volumes create evalhost_data --region iad --size 1
fly secrets set \
  GITHUB_APP_ID=5424942 \
  GITHUB_APP_PRIVATE_KEY="$(cat app.pem)" \
  GITHUB_WEBHOOK_SECRET='…' \
  EVALHOST_ACTION_TOKEN='…' \
  SECRET_BOX_KEY='…'
fly deploy
curl -fsS https://evalhost.fly.dev/health
```

Then set the GitHub App webhook to `https://<app>.fly.dev/webhook` and install the App.

There is no Modal app file. The same image is the process Modal would run. Set `EVALHOST_WORKER=external` and run `evalhost work` only when the queue drain is a separate process. Vercel stays on `web/`.

### Environment

| Variable | Where | Required to serve |
|---|---|---|
| `GITHUB_APP_ID` | host | For GitHub API calls. `5424942` for this App. |
| `GITHUB_APP_PRIVATE_KEY` | host | PEM. Newlines may be `\n`. |
| `GITHUB_WEBHOOK_SECRET` | host | Yes. `evalhost serve` refuses to listen without it. |
| `EVALHOST_ACTION_TOKEN` | host | For `POST /action/result` and for minting ingest tokens. |
| `EVALHOST_HOST` | host | Bind address. Default `127.0.0.1`. Docker and Fly set `0.0.0.0`. |
| `PORT` | host | Default `8787`. |
| `EVALHOST_STATE_DIR` | host | SQLite directory. Fly mounts `evalhost_data` at `/var/lib/evalhost`. |
| `EVALHOST_WORKER` | host | `inline` (default) drains the queue in the web process. `external` expects `evalhost work`. |
| `EVALHOST_ALLOW_PRIVATE` | host | Unset in production. `1` lets local demos call `127.0.0.1`. |
| `SECRET_BOX_KEY` | host and dashboard | 32 bytes, base64. Shared when both decrypt the same blobs. |
| `STRIPE_SECRET_KEY` | host | Test secret only. Checkout raises when it is unset. Do not put a live key here until you decide to charge. |
| `STRIPE_PRICE_TEAM`, `STRIPE_PRICE_SCALE` | host | Test-mode price ids. |
| `STRIPE_WEBHOOK_SECRET` | host | Signs `POST /stripe/webhook`. |
| `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` | host | Judges. `OPENROUTER_API_KEY` does not turn jev on. |
| `EVALBOT_JEV` | host | `1` selects jev when the suite decider is `auto`. Ingest forces stats either way. |
| `EVALBOT_ALLOWED_ENV`, `EVALBOT_ALLOWED_HOSTS` | host | Ceilings for suite interpolation and HTTP targets. |
| `DATABASE_URL` | dashboard | Neon pooled URL. Unset uses `.dashboard-data/`. |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `APP_ORIGIN` | dashboard | GitHub OAuth. Callback `https://<dashboard>/api/auth/callback`. |
| `EVALHOST_URL` | dashboard | Base URL of the host, when the dashboard calls it. |
| `DASHBOARD_DATA` | dashboard | Override for the local file store. |

Ingest tokens are not an environment variable on the host. Mint them (section 8) and store each one in the consumer repo as `EVALHOST_INGEST_TOKEN`.

## 8. Mint an ingest token

Run this against the host that will receive results. On Fly, `POST /ingest/tokens` writes the hash on the volume. The CLI writes the SQLite file in `EVALHOST_STATE_DIR` on the machine where you run it.

```bash
uv run evalhost ingest-token --repo eosterloh/familiar
```

Stdout is the token, once. Stderr is the 8-hex prefix. Save the token into the Familiar repository secret `EVALHOST_INGEST_TOKEN`. The host stores SHA-256 only.

```bash
curl -sS -X POST "https://<host>/ingest/tokens" \
  -H "X-Eval-Action-Token: $EVALHOST_ACTION_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"repo":"eosterloh/familiar"}'
```

Revoke with `uv run evalhost ingest-token --repo eosterloh/familiar --revoke-prefix <8 hex>` or `DELETE /ingest/tokens/<prefix>` and the same action-token header. The wire format, schema, and workflow are in [docs/ingest.md](docs/ingest.md).
