# Setup and go-live checklist

Nothing in this repo deploys itself, publishes packages, or charges a card. Code prep for Phase 1 is complete; the steps below are the remaining human-only actions. Until each variable is set, the matching command refuses or degrades cleanly instead of guessing.

Provisional product name in user-facing copy: **vibecheck**. Code identifiers: `evalcore` (Python module), `evalbot` (PyPI distribution and CLI), and `evalhost` (webhook host).

## Ordered human steps to go live

1. **Confirm GitHub Actions CI is green (section 1):** merge the Phase 1 PR to `main` and confirm **ci** passes on GitHub.
2. **Deploy the landing page / dashboard on Vercel (section 3):** create a Vercel project with Root Directory = `web`. It deploys cleanly with **zero env vars** (`/` is static, `/login` and `/app` degrade gracefully with no 500s). Add Neon, OAuth, `SECRET_BOX_KEY`, and `EVALHOST_URL` once ready for sign-in.
3. **Deploy `evalhost` (section 7):** deploy to Fly (with volume) or Docker with `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET`, `EVALHOST_ACTION_TOKEN`, and `SECRET_BOX_KEY`. Confirm `GET /health` returns `{"ok":"true","service":"evalhost"}`.
4. **Wire up the GitHub App (section 2):** set the webhook URL on `evalbot-eosterloh` (App ID `5424942`) to `https://<host>/webhook`, then install it on a repository you control.
5. **Publish `evalbot` to PyPI and tag `v0.1.0` ([docs/RELEASE.md](docs/RELEASE.md)):** add the `evalbot` Trusted Publisher on pypi.org, push tag `v0.1.0` to trigger `.github/workflows/release.yml`, and verify `uvx evalbot --version`.
6. **Create the public demo repo:** run `./scripts/make_demo_repo.sh` (with `ACTION_REF=v0.1.0` after tagging) to create `eosterloh/vibecheck-demo` and open the three demo PRs (pass, blocked regression, latency warning).
7. **Stripe test mode + Familiar ingest (sections 4 and 8):** create test-mode products/webhook on Stripe, leave live keys unset, and mint an ingest token for `eosterloh/familiar`.
8. **Launch outreach ([docs/LAUNCH_DRAFTS.md](docs/LAUNCH_DRAFTS.md)):** replace `<DASHBOARD_URL>` and `<DEMO_REPO_URL>` with the live URLs and post/send when ready.

---

## 1. GitHub Actions on this repo

The workflow `.github/workflows/ci.yml` is active on `main`. Commits pushed by an integration or bot token without the `workflows` permission may not auto-trigger Actions.

Do this once from your user account:

1. Repo **Settings -> Actions -> General**: allow all actions and reusable workflows; workflow permissions **Read and write**.
2. If the repo is private, check **Settings -> Billing and plans** and ensure the spending limit is above `$0`.
3. Open the **Actions** tab, choose **ci**, and click **Run workflow** (`workflow_dispatch`).
4. Confirm green runs for `ruff`, `mypy`, non-live `pytest`, offline calibration `--check`, `demos/acceptance.py --quick`, `vitest`, and `next build`.

## 2. GitHub App

The GitHub App `evalbot-eosterloh` (App ID `5424942`) is registered and not yet installed. Leave it uninstalled until `evalhost` is up and `GET /health` succeeds.

Permissions (and no more):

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
- Generate a webhook secret and set `GITHUB_WEBHOOK_SECRET`.
- Generate a private key, set `GITHUB_APP_PRIVATE_KEY` (literal `\n` newlines accepted), and set `GITHUB_APP_ID=5424942`.
- `evalhost serve` refuses to listen without `GITHUB_WEBHOOK_SECRET`. It drains the job queue in-process by default (`EVALHOST_WORKER=inline`); set `EVALHOST_WORKER=external` and run `evalhost work` only for a separate worker process.

`uv run evalhost permissions` prints this same permissions table.

For private endpoints the hosted worker cannot reach, use Action mode (`eosterloh/vibecheck/host/action@v0.1.0` with `EVALHOST_ACTION_TOKEN`), or run standalone in GitHub Actions without `evalhost` (`eosterloh/vibecheck@v0.1.0`). See [docs/actions.md](docs/actions.md) and [docs/action-mode.md](docs/action-mode.md).

Leave `EVALHOST_ALLOW_PRIVATE` unset in production. Metadata IPs are always blocked even when it is set.

## 3. Dashboard on Vercel and Neon

`web/` is configured to deploy to Vercel with **Root Directory = `web`** and **zero environment variables**:

- `/` renders statically with the product overview, 2-minute quickstart, three real acceptance PR scorecards, pricing, and CTAs.
- Without `DATABASE_URL`, the local file store automatically falls back to `/tmp/vibecheck-dashboard/store.json` on Vercel's read-only serverless filesystem so `/app`, `/app/runs`, `/app/inbox`, `/app/secrets`, and `/login` render clean unconfigured states (HTTP 200, zero 500s).

When you are ready to enable persistent storage and GitHub sign-in:

1. Create a Neon database and set `DATABASE_URL` (pooled connection string) in Vercel.
2. From `web/`: run `npx drizzle-kit push` against that database (`web/src/db/schema.ts`).
3. Create a GitHub OAuth app with callback URL `https://<dashboard>/api/auth/callback` and set `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, and `APP_ORIGIN` in Vercel.
4. Set `EVALHOST_URL` in Vercel to point at your deployed `evalhost` base URL.
5. Generate `SECRET_BOX_KEY` (32 random bytes, base64) and set the same value in both `evalhost` and Vercel:

```bash
python3 -c "import os,base64; print(base64.b64encode(os.urandom(32)).decode())"
```

## 4. Stripe

Plans enforced in code: **Free $0 / 50 PR runs / $5 judge budget**, **Team $49 / 500 / $100**, **Scale $199 / 5000 / $1000**.

Create matching Products and Prices in Stripe **test mode**:

- `STRIPE_SECRET_KEY`: test secret key. When unset, checkout raises and no charge is attempted.
- `STRIPE_PRICE_TEAM` and `STRIPE_PRICE_SCALE`: Stripe price IDs for Team ($49) and Scale ($199).
- `STRIPE_WEBHOOK_SECRET`: signing secret for `POST /stripe/webhook`.
- On `checkout.session.completed`, metadata must include `plan` (`team` or `scale`) and `repo` (`owner/name`). The webhook updates the repo plan and stores no card data.

## 5. Judge and jev keys

- `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or `OPENROUTER_API_KEY`: enables LLM judges (and `ANSWER_BACKEND=llm` in the demo). Without any key, offline heuristics run deterministically.
- `EVALBOT_JEV=1`: enables jev when `gate.decider` is `auto` (requires `OPENROUTER_API_KEY`). Setting `OPENROUTER_API_KEY` alone does not turn jev on.
- `EVALBOT_ALLOWED_ENV`: credential env names a suite is allowed to interpolate. A PR suite cannot opt itself in.
- `EVALBOT_ALLOWED_HOSTS`: host ceiling for HTTP targets.

## 6. Local smoke test before deploying

```bash
uv run pytest -q host/tests/test_e2e_flow.py
```

This tests the full GitHub App install -> setup PR -> degraded preview failing check flow using `MemoryGitHub` with zero external credentials.

## 7. Deploy the host

`evalhost serve` binds `127.0.0.1` by default (`EVALHOST_HOST` or `--host` overrides), listens on `$PORT` (default `8787`), and exits immediately if `GITHUB_WEBHOOK_SECRET` is unset. SQLite state (`state.sqlite`, `jobs.sqlite`) lives in `$EVALHOST_STATE_DIR` (default `.evalhost`).

### Local

```bash
export GITHUB_APP_ID=5424942
export GITHUB_APP_PRIVATE_KEY="$(cat app.pem)"
export GITHUB_WEBHOOK_SECRET='...'
export EVALHOST_ACTION_TOKEN='...'
export SECRET_BOX_KEY='...'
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

### Fly

Rename `app` in `fly.toml` if `evalhost` is taken. Create the app and volume before `fly deploy` (`auto_stop_machines = "off"` keeps webhooks live; the volume preserves baselines and token hashes):

```bash
fly apps create evalhost
fly volumes create evalhost_data --region iad --size 1
fly secrets set \
  GITHUB_APP_ID=5424942 \
  GITHUB_APP_PRIVATE_KEY="$(cat app.pem)" \
  GITHUB_WEBHOOK_SECRET='...' \
  EVALHOST_ACTION_TOKEN='...' \
  SECRET_BOX_KEY='...'
fly deploy
curl -fsS https://evalhost.fly.dev/health
```

### Environment reference

| Variable | Where | Required to serve |
|---|---|---|
| `GITHUB_APP_ID` | host | For GitHub API calls (`5424942` for `evalbot-eosterloh`). |
| `GITHUB_APP_PRIVATE_KEY` | host | PEM (literal `\n` accepted). |
| `GITHUB_WEBHOOK_SECRET` | host | Yes. `evalhost serve` refuses to listen without it. |
| `EVALHOST_ACTION_TOKEN` | host | For `POST /action/result` and minting ingest tokens. |
| `EVALHOST_HOST` | host | Bind address (default `127.0.0.1`; Docker/Fly set `0.0.0.0`). |
| `PORT` | host | Default `8787`. |
| `EVALHOST_STATE_DIR` | host | SQLite directory (Fly mounts `evalhost_data` at `/var/lib/evalhost`). |
| `EVALHOST_WORKER` | host | `inline` (default) or `external` (with `evalhost work`). |
| `EVALHOST_ALLOW_PRIVATE` | host | Unset in production (`1` allows `127.0.0.1` for local demos). |
| `SECRET_BOX_KEY` | host and dashboard | 32 bytes base64, shared if both decrypt the same blobs. |
| `STRIPE_SECRET_KEY` | host | Test secret only until ready to charge. |
| `STRIPE_PRICE_TEAM`, `STRIPE_PRICE_SCALE` | host | Test-mode Stripe price IDs. |
| `STRIPE_WEBHOOK_SECRET` | host | Signs `POST /stripe/webhook`. |
| `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` | host | Optional LLM judges. |
| `EVALBOT_JEV` | host | `1` enables jev when suite decider is `auto`. |
| `EVALBOT_ALLOWED_ENV`, `EVALBOT_ALLOWED_HOSTS` | host | Ceilings for suite env interpolation and HTTP targets. |
| `DATABASE_URL` | dashboard | Neon pooled URL. Unset degrades to local/tmp file store. |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `APP_ORIGIN` | dashboard | GitHub OAuth (`https://<dashboard>/api/auth/callback`). |
| `EVALHOST_URL` | dashboard | Base URL of deployed `evalhost`. |
| `DASHBOARD_DATA` | dashboard | Override path for local file store. |

## 8. Mint an ingest token

Mint on the deployed host (CLI writes local SQLite; HTTP endpoint writes to the deployed volume):

```bash
# Locally:
uv run evalhost ingest-token --repo eosterloh/familiar

# Against a deployed host:
curl -sS -X POST "https://<host>/ingest/tokens" \
  -H "X-Eval-Action-Token: $EVALHOST_ACTION_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"repo":"eosterloh/familiar"}'
```

Save the returned token in the consumer repo as secret `EVALHOST_INGEST_TOKEN` (only SHA-256 is stored on the host). Revoke with `DELETE /ingest/tokens/<8-hex-prefix>` or `uv run evalhost ingest-token --repo eosterloh/familiar --revoke-prefix <prefix>`. See [docs/ingest.md](docs/ingest.md).
