# Security

A pull request can change `suite.yaml`. The host does not trust that file.

- The gate reads the suite and the baseline from the base branch.
- A change on the head branch to cases, metrics, judge, or gate config is an infra error.
- Jinja templates render in a `SandboxedEnvironment`.
- `${ENV}` interpolation cannot read credential names unless `EVALBOT_ALLOWED_ENV` lists them. The suite's `allowed_env` can only narrow that set.
- `EVALBOT_ALLOWED_HOSTS` is a ceiling. The suite cannot widen it.
- The host refuses metadata addresses, including `169.254.169.254`, even if private hosts are allowed for a local demo.
- `evalbot init -H` refuses to write a literal secret header. `evalbot validate` exits 3 if one is already in the file.
- Stored run JSON redacts credential-shaped values and fields such as `authorization` and `api_key`.
- Dashboard secrets are AES-256-GCM. The key is `SECRET_BOX_KEY` and is not stored next to the ciphertext.
- Stripe webhook bodies are checked with `STRIPE_WEBHOOK_SECRET`. No card data is stored.
- jev cannot raise a verdict above the stats gate.
- Ingest tokens are per repository. SQLite stores the SHA-256 digest and an 8-hex prefix. The plaintext is returned once at mint time. `EVALHOST_ACTION_TOKEN` mints and revokes those tokens and authorizes `POST /action/result`. `POST /ingest/results` requires `Authorization: Bearer` with the per-repo token, and the body `repo` must be the repository that token was minted for.

`EVALHOST_ALLOW_PRIVATE=1` is for local tests only.
