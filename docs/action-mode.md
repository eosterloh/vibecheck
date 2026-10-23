# Action mode

Use this when the endpoint is private and the hosted worker cannot reach it.

1. Set `EVALHOST_ACTION_TOKEN` on the host.
2. In the private repository, add a workflow that runs on `pull_request` and uses `host/action/action.yml`.
3. The action runs `evalbot run` on the runner, where the endpoint is reachable, and `POST`s the RunResult to `/action/result` with `X-Eval-Action-Token`.
4. The host loads the suite and baseline from the base branch, gates the uploaded run, and updates the sticky comment and the check run.

The token is not a GitHub token. A missing or wrong token is rejected. The uploaded run is still judged against the base suite, so a fork cannot swap the suite in the same request and have that swap trusted.

A repository that already computes its own metrics uploads them with `host/action/ingest/action.yml`. See [ingest.md](ingest.md).
