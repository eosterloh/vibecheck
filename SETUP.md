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

Create a GitHub App (not an OAuth app) owned by you.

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

1. Confirm Actions is green (section 1).
2. Run the local end-to-end test: `uv run pytest -q host/tests/test_e2e_flow.py`.
3. Register the GitHub App and set the four GitHub variables.
4. Set `SECRET_BOX_KEY`.
5. Create the Neon database and the Vercel project. Leave them unpublished until OAuth works on a preview URL.
6. Create Stripe test products. Pay with a test card only after you have watched one webhook set the plan.
7. Install the App on a repository you control. The setup agent should open one pull request. A later pull request that regresses the endpoint should get a failing check.

If a step is blocked, the agent opens one comment or issue that says what to reply. It should not open a second one for the same block.
