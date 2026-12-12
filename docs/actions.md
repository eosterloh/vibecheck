# GitHub Actions integration

vibecheck ships three composite GitHub Actions in this repository. None of them require cloning this repo or installing `evalbot` into your application dependencies.

| Action | Use when | Needs `evalhost`? |
|---|---|---|
| `eosterloh/vibecheck@v0.1.0` (root `action.yml`) | You want PR scorecards and gating directly inside GitHub Actions | No |
| `eosterloh/vibecheck/host/action@v0.1.0` | Your endpoint is inside a private network and you run `evalhost` | Yes |
| `eosterloh/vibecheck/host/action/ingest@v0.1.0` | You already run your own eval script and want `evalhost` to gate it | Yes |

Before tagging `v0.1.0`, pin a commit SHA or `@main`.

## 1. Standalone PR gate (`action.yml`, no App install)

Runs `evalbot check`, writes the Markdown scorecard to the GitHub Actions Step Summary, posts or updates a sticky `<!-- evalbot-scorecard -->` comment on the pull request, and exits with `evalbot`'s exact exit code (`0` pass, `1` fail, `2` warn with `fail_on: warn`, `3` infra error).

```yaml
name: vibecheck

on:
  pull_request:

permissions:
  contents: read
  pull-requests: write

jobs:
  eval-gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Start your app or preview server
        run: ./scripts/start-preview.sh

      - name: Gate pull request with vibecheck
        uses: eosterloh/vibecheck@v0.1.0
        env:
          # Optional: set one key for LLM judges; omit to use deterministic offline heuristics.
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
        with:
          suite: .evals/suite.yaml
          baseline: .evals/baseline.json
          target_url: http://127.0.0.1:8851/ask
          fail_on: fail
          post_comment: "true"
```

### Inputs

| Input | Default | Meaning |
|---|---|---|
| `suite` | `.evals/suite.yaml` | Path to suite file |
| `baseline` | `.evals/baseline.json` | Path to baseline file |
| `target_url` | `""` | Override `target.url` (preview deploy or localhost server) |
| `fail_on` | `fail` | `fail` or `warn` |
| `judge` | `""` | Override judge (`default`, `strict`, `offline`, or LiteLLM model) |
| `rerun` | `"true"` | Auto-rerun once when borderline |
| `allow_python` | `"false"` | Allow imported sandboxed Python graders |
| `post_comment` | `"true"` | Upsert sticky PR comment on `pull_request` events |
| `github_token` | `${{ github.token }}` | Token for commenting (needs `pull-requests: write`) |
| `evalbot_spec` | `""` | Optional `uvx --from` override (defaults to bundled `core/`) |

### Outputs

- `exit_code`: `0`, `1`, `2`, or `3`
- `scorecard_path`: path to the generated Markdown scorecard in `$RUNNER_TEMP`

See `demo-repo/.github/workflows/vibecheck.yml` for a complete working example.

## 2. Private-endpoint Action mode (`host/action`)

Runs `evalbot run` inside your CI network and uploads the `RunResult` JSON to `POST /action/result` on your deployed `evalhost`. See [docs/action-mode.md](action-mode.md).

## 3. External results ingest (`host/action/ingest`)

Uploads an `external-results/v1` JSON file produced by your own eval runner to `POST /ingest/results` on `evalhost`. See [docs/ingest.md](ingest.md).

## Troubleshooting: workflow did not trigger automatically

If you commit a workflow file using a bot/integration token or `GITHUB_TOKEN`, GitHub will not trigger workflows automatically unless the pushing app has the `workflows` permission and Actions is enabled on the repository.

On this repository (see `SETUP.md` section 1):
1. Check **Settings -> Actions -> General** (allow all actions, read/write workflow permissions).
2. On private repos, confirm **Settings -> Billing and plans** spending limit is above `$0`.
3. Open the **Actions** tab, select the workflow, and click **Run workflow** (`workflow_dispatch`).
