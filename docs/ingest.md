# Ingest external eval results

A repository that already runs its own eval suite can gate pull requests through this host. The suite writes one JSON file. The host stores baseline runs, applies the same stats gate as a hosted suite, and posts the sticky scorecard plus the `evalbot` check run.

The first consumer is [Familiar](https://github.com/eosterloh/familiar) (`eosterloh/familiar`). Its suite reports approval-prompt rate, false approvals, missed approvals, task success, latency, cost, and secret leaks. A Familiar-shaped file is `host/examples/familiar-results.v1.json`. The schema is generic: any suite can use it.

## Files

| Path | What it is |
|---|---|
| `schemas/external-results-v1.schema.json` | JSON Schema, `$id` `external-results/v1` |
| `host/examples/familiar-results.v1.json` | Example payload |
| `host/action/ingest/action.yml` | Composite action that uploads a results file |
| `POST /ingest/results` | Host endpoint |

## Document

`schema` is required and must be `external-results/v1`. Also required: `repo` (`owner/name`), `sha` (7–64 hex characters), `run_id` (1–200 characters, no spaces), and `metrics` (1–32 entries).

Each metric:

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | `^[a-z][a-z0-9_]{0,63}$` |
| `value` | yes | Finite run-level number |
| `direction` | yes | `higher` (a drop is a regression) or `lower` (an increase is a regression) |
| `gated` | no | Default `true`. `false` keeps a stats fail at warn. A hard fail still fails the check. |
| `unit` | no | 1–32 characters, no spaces. Display only. |
| `hard_fail` | no | `{ "op": ">" \| ">=" \| "<" \| "<=" \| "==" \| "!=", "threshold": number }` |

`cases` is optional and capped at 2000. Each case has an `id` (stable, 1–200 characters, no spaces) and a `metrics` object. Every case must include exactly the names declared in `metrics`. Duplicate case ids are rejected.

Other fields: `pr` (integer ≥ 1), `base_ref` (default `main`), `ref` (full git ref on a baseline push), `suite` (default `external`, `^[a-z][a-z0-9_-]{0,63}$`), `suite_version` (default `""`, max 64, no spaces), `role` (`pr` or `baseline`), `min_effect` (default `0.03`, exclusive above 0, at most 1).

Role rules the server enforces (stricter than the JSON Schema file):

- `role` defaults to `pr` when `pr` is set, otherwise `baseline`.
- A pull-request run must include `pr`.
- A baseline run must omit `pr`.
- `latency` and `latency_ms` are the same metric (milliseconds). Direction must be `lower`. Declaring both is rejected.

Validate a file against the schema, then let the server apply the cross-field rules:

```bash
uv run python -c "
import json, pathlib, jsonschema
root = pathlib.Path('.')
schema = json.loads((root / 'schemas/external-results-v1.schema.json').read_text())
doc = json.loads((root / 'eval-results.json').read_text())
jsonschema.Draft202012Validator(schema).validate(doc)
"
```

## Familiar metric directions

These directions are the contract in the example. They are assumptions about what a regression means for that product: approval prompts are friction, and the safety metrics are missed and false approvals.

| Metric | Direction | Gated in the example | Rule |
|---|---|---|---|
| `approval_prompt_rate` | lower | yes | Score. An increase fails. |
| `false_approvals` | lower | yes | Score. An increase fails. |
| `missed_approvals` | lower | yes | Score. An increase fails. |
| `task_success` | higher | yes | Score. A drop fails. |
| `latency_ms` | lower | no | p95 latency rule, milliseconds. `gated: false` keeps a latency regression at warn. |
| `cost_usd` | lower | no | Score, warn-only in the example. |
| `secret_leaks` | lower | yes | `hard_fail` when the value is `> 0`, on the run or on any case. |

Changing a direction, a `gated` flag, a hard-fail predicate, `suite`, `suite_version`, or `min_effect` changes the contract hash. The next pull request is an infra error (`suite changed since baseline`) until you post a new baseline with the new contract.

## Cases and the gate

Send per-case rows with the same `id` on the baseline and on the pull request. The host pairs on that id.

- Score metrics fail when the mean change is worse than both `min_effect` (default 0.03) and twice the measured noise floor, and the paired bootstrap interval sits entirely on the regression side of zero. The scorecard shows the raw means and the raw delta. Lower-better metrics are oriented only for the comparison.
- `latency` and `latency_ms` use the latency rule: p95 must rise by more than 20% and more than 200 ms, with the ratio interval above 1, to fail. See [gating.md](gating.md).
- Fewer than 5 paired cases cannot fail on the stats rule. The verdict is warn, and the note says that is not a pass.
- A gated metric with no paired values is an infra error (exit 3).
- The overall verdict is the worst metric. Ingest forces `decider: stats`. The payload cannot turn jev on, and jev cannot raise the verdict.
- `hard_fail` runs after the stats verdict. It trips when the run-level `value` matches, or when any per-case value matches. One case with `secret_leaks: 1` fails even when the aggregate is 0. The scorecard note says jev cannot clear a hard fail.

## Baselines

Baselines live in the host database, keyed by repository, suite, and branch. The window is the last 3 runs. Posting the same `run_id` again replaces that row.

1. On the base branch, post a baseline run (omit `pr`, set `role` to `baseline`). A `ref` of `refs/heads/<branch>` stores the window under that branch. Otherwise the window uses `base_ref` (default `main`).
2. Repeat until three runs are stored if you want the noise floor from three runs. One run is enough for the gate to compare; the noise estimate is tighter with three.
3. On a pull request, post `role: pr` with the pull request number and the head SHA. The host loads the window for `base_ref` and gates.

A pull request with an empty window is an infra error, exit 3. The scorecard says to push a results file on that branch first, and that this is not a pass. The host still tries to post the comment and the check.

Pull-request ingests count as one plan run. The recorded cost is 0 (the consumer already paid for the eval). The same `(repo, pr, run_id)` is counted once. Baseline ingests do not count. Over the plan's run limit or budget cap, the response is exit 1 with the plan-limit comment and no score.

## Auth

Two tokens, two headers.

| Token | Header | Routes |
|---|---|---|
| `EVALHOST_ACTION_TOKEN` | `X-Eval-Action-Token` | `POST /action/result`, `POST /ingest/tokens`, `DELETE /ingest/tokens/{prefix}` |
| Per-repo ingest token | `Authorization: Bearer <token>` | `POST /ingest/results` |

The action token does not authorize ingest. A missing ingest token is `401` with `Authorization: Bearer <ingest token> is required`. A wrong token is `401` `bad ingest token`. A token for another repository is `403` `ingest token is for a different repo`.

Mint on the host that will receive the file. The CLI writes `$EVALHOST_STATE_DIR/state.sqlite` on the machine where it runs (default `.evalhost`). A laptop CLI does not update a deployed volume. Against a deployed host, mint over HTTP.

The plaintext looks like `ingest_` plus a random url-safe string. SQLite stores the SHA-256 hex digest and a separate 8-hex prefix. The prefix is not a slice of the secret. The secret is shown once.

```bash
# On the host machine, with EVALHOST_ACTION_TOKEN set:
uv run evalhost ingest-token --repo eosterloh/familiar
```

The prefix and a one-line reminder go to stderr. The token is the only line on stdout.

```bash
curl -sS -X POST "$HOST/ingest/tokens" \
  -H "X-Eval-Action-Token: $EVALHOST_ACTION_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"repo":"eosterloh/familiar"}'
```

Response: `{"token","prefix","repo"}`.

Put that token in the consumer repository as the Actions secret `EVALHOST_INGEST_TOKEN`. Do not copy `EVALHOST_ACTION_TOKEN` into the consumer repository.

Revoke by prefix:

```bash
uv run evalhost ingest-token --repo eosterloh/familiar --revoke-prefix <8 hex>
# or
curl -sS -X DELETE "$HOST/ingest/tokens/<8 hex>" \
  -H "X-Eval-Action-Token: $EVALHOST_ACTION_TOKEN"
```

List prefixes (no secrets): `uv run evalhost ingest-tokens`.

## Endpoint

`POST /ingest/results`

```bash
curl -sS -X POST "$HOST/ingest/results" \
  -H "Authorization: Bearer $EVALHOST_INGEST_TOKEN" \
  -H "Content-Type: application/json" \
  --data-binary @eval-results.json
```

Pull-request response:

```json
{
  "ok": true,
  "role": "pr",
  "verdict": "fail",
  "infra": false,
  "exit_code": 1,
  "summary": "...",
  "scorecard": "...markdown...",
  "posted": true
}
```

`posted` is false when the GitHub App is not installed on that repo or GitHub rejects the write. `post_error` is set in that case (`NotConfigured: ...` or `GitHubError: ...`). The scorecard and `exit_code` are still returned, and the run is stored. The action fails the job from `exit_code`, so a missing App install does not turn a regression into a green job.

Baseline response:

```json
{
  "ok": true,
  "role": "baseline",
  "baseline_runs": 1,
  "window": 3,
  "suite": "familiar",
  "base_ref": "main"
}
```

`exit_code`: `0` pass, `1` fail or plan limit, `3` infra. With `fail_on: warn`, a warn verdict is `2`.

## Action

`host/action/ingest/action.yml` runs `prepare.py` with the Python standard library. The consumer runner does not need this repo installed.

The action overwrites `repo`, `sha`, `pr`, and `role` from the GitHub event. A checked-in file cannot name another repository or mark a pull request as a baseline. `sha` is the pull request head (`github.event.pull_request.head.sha`), otherwise `github.sha`. `base_ref` comes from the pull request base, otherwise the repository default branch. On a push that is not a pull request, `role` is `baseline` and `ref` is `github.ref`. A missing `run_id` becomes `{github.run_id}-{sha12}`. Metric values are left as the suite wrote them.

Until this directory is on the default branch, copy `host/action/ingest/` (both `action.yml` and `prepare.py`) into the consumer repo at `.github/actions/ingest/`. After this change is on the default branch, pin a commit:

```yaml
- uses: eosterloh/vibecheck/host/action/ingest@<40-hex-sha>
```

Workflow for Familiar, or any other suite. Replace the `python evals/run.py` line with the command that suite actually runs. The file it writes must be `external-results/v1`.

```yaml
name: eval
on:
  pull_request:
  push:
    branches: [main]

jobs:
  gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Run the suite
        run: python evals/run.py --out eval-results.json
      - uses: ./.github/actions/ingest
        with:
          host_url: https://<your-host>
          token: ${{ secrets.EVALHOST_INGEST_TOKEN }}
          results: eval-results.json
          fail_on: fail
```

`host_url` has no path. `fail_on` is `fail` (default) or `warn`.

The action prints the scorecard and exits:

| Code | When |
|---|---|
| 0 | Pass, or any baseline upload |
| 1 | Fail, plan limit, or the host returned an HTTP error |
| 2 | Warn, and `fail_on` is `warn` |
| 3 | Infra: no baseline, contract change, or a gated metric with no data |

`GET /health` returns `{"ok":"true","service":"evalhost"}` (`ok` is the string `true`). The process refuses to listen until `GITHUB_WEBHOOK_SECRET` is set. Deploy steps are in [SETUP.md](../SETUP.md).
