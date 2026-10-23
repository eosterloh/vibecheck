# Demo pull requests

The Parcelpath docs app in `demos/rag_app` is the target. `demos/acceptance.py` starts one server per variant and gates them. The three shapes a buyer should see:

| Pull request | How to run the app | Expected check |
|---|---|---|
| Pass | `NOOP=1` (same answers) | pass. Non-pass rate on repeats stays at or under 10%. |
| Blocked | `PROMPT=degraded` | fail on a gated metric, usually faithfulness. |
| Latency | `SLEEP_MS=500` | latency warn, and no gated fail. |

`uv run python demos/acceptance.py --quick` runs that matrix.

`host/tests/test_e2e_flow.py` is the install path: a repository with no suite, a setup pull request, then a degraded preview that gets a failing check. It does not need GitHub credentials.

`ANSWER_BACKEND=llm` uses a real model when a key is set. The acceptance script leaves the backend on `offline`.
