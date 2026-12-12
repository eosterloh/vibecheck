# Action mode (private endpoints)

Use Action mode when your preview or staging endpoint is inside a private VPC or CI runner and cannot be reached from a hosted `evalhost` server.

> If you do **not** run `evalhost` at all and want GitHub Actions to run the full gate standalone, use the root action (`uses: eosterloh/vibecheck@v0.1.0`) described in [docs/actions.md](actions.md) instead.

## How private-endpoint Action mode works

1. On your `evalhost` server, set `EVALHOST_ACTION_TOKEN` to a long random secret.
2. In your application repository, add `EVALHOST_ACTION_TOKEN` as a GitHub Actions secret.
3. Add a `pull_request` workflow that calls `eosterloh/vibecheck/host/action@v0.1.0`:

```yaml
name: vibecheck-private

on:
  pull_request:

jobs:
  eval:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Start private endpoint
        run: ./scripts/start-local-app.sh

      - name: Run eval suite and upload to evalhost
        uses: eosterloh/vibecheck/host/action@v0.1.0
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
        with:
          host_url: https://evalhost.example.com
          token: ${{ secrets.EVALHOST_ACTION_TOKEN }}
          suite: .evals/suite.yaml
          target_url: http://127.0.0.1:8851/ask
          pr: ${{ github.event.pull_request.number }}
          sha: ${{ github.event.pull_request.head.sha }}
          base_ref: ${{ github.event.pull_request.base.ref }}
```

4. The composite action sets up `uv` and Python 3.12, runs `evalbot run` against `target_url` inside your runner (no local clone of `vibecheck` required), and `POST`s the `RunResult` JSON to `https://<host>/action/result` with `X-Eval-Action-Token`.
5. `evalhost` loads `.evals/suite.yaml` and the baseline from the **base branch** (not the PR branch), gates the uploaded run, and posts the sticky `evalbot-scorecard` comment and `evalbot` GitHub check run.

## Security guarantees

- `EVALHOST_ACTION_TOKEN` is checked with constant-time comparison; missing or invalid tokens return `401`.
- Because `evalhost` always loads the suite and baseline from the base branch and verifies `suite_hash`, a pull request or fork cannot weaken the suite or gate thresholds in the same PR.

## Already have a custom eval suite?

If your repository already computes its own metrics and just wants vibecheck's statistical gate and PR comments, upload an `external-results/v1` JSON file with `eosterloh/vibecheck/host/action/ingest@v0.1.0`. See [docs/ingest.md](ingest.md).
