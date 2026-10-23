# Migrating from OpenAI Evals

From a machine that has the key, the key stays in the process:

```bash
uv run evalbot import-openai --eval-id eval_... --out .evals/suite.yaml
```

Or export the eval JSON and upload it. The dashboard migrate page and `POST /migrate` accept `{ "repo", "export" }`. They reject a body that contains `api_key`. The host opens a pull request with `.evals/suite.yaml` and `.evals/MIGRATION_REPORT.md`.

Unknown graders are listed in the report. They are not dropped silently. Python graders are imported only with `--allow-python` and run in a sandbox.

OpenAI Evals shuts down on 30 Nov 2026. Import before then if you still need historical runs (`--include-runs`).
