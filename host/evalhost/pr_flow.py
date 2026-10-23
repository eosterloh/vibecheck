"""Gate a pull request using the suite and baseline from the base branch.

The head branch's suite.yaml is not trusted. A change to it is reported as an infra error.
A dead endpoint is an infra error, not a quiet pass and not a fake quality regression.
"""

from __future__ import annotations

import json

from evalcore.cost import sample_note, stratified_subset, unsampled_verdict
from evalcore.generate.docs import Doc
from evalcore.models import Baseline, GateResult, RunResult, Suite, Verdict
from evalcore.report import headline, render_markdown
from evalcore.runner import RunOptions
from evalcore.stats.jev import JevGate
from evalcore.suite_io import suite_hash

from .budget import run_within_budget, sample_size
from .github import GitHub
from .messages import ASK_URL, blocked_body, scorecard_body
from .proposals import new_doc_paths, proposal_comment, propose_cases
from .setup_agent import BASELINE_PATH, SUITE_PATH
from .ssrf import SsrfError, check_outbound
from .state import State

_RANK: dict[str, int] = {"pass": 0, "warn": 1, "fail": 2}


def _measured(suite: Suite) -> dict[str, object]:
    """What a pull request must not change. The preview URL is chosen by the host, not the file."""
    data: dict[str, object] = suite.model_dump(mode="json")
    target = data.get("target")
    if isinstance(target, dict):
        target.pop("url", None)
    return data


def _load_suite_text(text: str) -> Suite:
    import tempfile
    from pathlib import Path

    from evalcore.suite_io import load_suite

    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as handle:
        handle.write(text)
        path = Path(handle.name)
    try:
        return load_suite(path)
    finally:
        path.unlink(missing_ok=True)


def _load_baseline(text: str) -> Baseline:
    return Baseline.model_validate(json.loads(text))


def _bump(verdict: Verdict, floor: Verdict) -> Verdict:
    return verdict if _RANK[verdict] >= _RANK[floor] else floor


def _infra(gate: GateResult, note: str) -> GateResult:
    verdict = _bump(gate.verdict, "warn")
    return gate.model_copy(
        update={
            "infra": True,
            "verdict": verdict,
            "notes": [*gate.notes, note],
            "reasoning": note,
        }
    )


def _conclusion(gate: GateResult) -> str:
    code = gate.exit_code("fail")
    if code in {1, 3}:
        return "failure"
    if gate.verdict == "warn":
        return "neutral"
    return "success"


async def run_check(
    gh: GitHub,
    state: State,
    *,
    repo: str,
    pr: int,
    base_ref: str,
    head_sha: str,
    target_url: str | None,
    allow_private: bool,
    uploaded_run: RunResult | None = None,
    budget_remaining: float | None = None,
) -> GateResult | None:
    base_suite = gh.read_file(repo, base_ref, SUITE_PATH)
    base_baseline = gh.read_file(repo, base_ref, BASELINE_PATH)
    if not base_suite or not base_baseline:
        return None
    suite = _load_suite_text(base_suite)
    baseline = _load_baseline(base_baseline)
    head_suite = gh.read_file(repo, gh.pull(repo, pr).head, SUITE_PATH)
    suite_changed = head_suite is not None and _measured(suite) != _measured(_load_suite_text(head_suite))

    if uploaded_run is None:
        if not target_url:
            gh.upsert_comment(
                repo,
                pr,
                blocked_body("This pull request has no preview URL.", ASK_URL),
                marker="evalbot-blocked",
            )
            state.add_blocked(repo, pr, "no preview URL", ASK_URL)
            return None
        try:
            check_outbound(target_url, allow_private=allow_private)
        except SsrfError as exc:
            note = f"refusing to call {target_url}: {exc}. This is an infra error, not a pass."
            gate = _empty_infra(suite.name, note)
            _publish(gh, state, repo, pr, head_sha, gate, [])
            return gate
        sampled = False
        if budget_remaining is not None:
            keep = sample_size(len(suite.cases), budget_remaining)
            if keep is not None and keep < len(suite.cases):
                suite = suite.model_copy(update={"cases": stratified_subset(suite.cases, keep, seed=0)})
                sampled = True
        run, stopped = await run_within_budget(
            suite,
            RunOptions(judge_model=suite.judge.model, target_url=target_url, label="pr"),
            budget_remaining if budget_remaining is not None else 1e9,
        )
        run = run.model_copy(update={"suite_hash": suite_hash(_load_suite_text(base_suite))})
        runs = [run]
    else:
        runs = [uploaded_run]
        sampled = False
        stopped = False

    if runs and all(case.response.error for run in runs for case in run.cases) and runs[0].cases:
        note = "Every case failed to reach the endpoint. This is an infra error, not a pass."
        gate = _empty_infra(suite.name, note)
        _publish(gh, state, repo, pr, head_sha, gate, runs)
        return gate

    gate = JevGate().decide(baseline.runs, runs, suite.gate, metrics=suite.effective_metrics())
    if suite_changed:
        gate = _infra(
            gate,
            "suite.yaml on the pull request differs from the base branch. "
            "The gate scored the base suite. This is an infra error, not a pass.",
        )
    if sampled or stopped:
        note = sample_note(len(runs[0].cases), len(_load_suite_text(base_suite).cases))
        if stopped:
            note = "Stopped early because the budget cap was reached. " + note
        verdict = unsampled_verdict(gate.verdict)
        gate = gate.model_copy(update={"verdict": verdict, "notes": [*gate.notes, note], "reasoning": note})
    _publish(gh, state, repo, pr, head_sha, gate, runs)
    _propose_docs(gh, repo, pr, base_ref)
    return gate


def accept_run(gh: GitHub, *, repo: str, base_ref: str, run: RunResult, keep: int = 3) -> str:
    """Roll a run into the baseline on the base branch. Refuses a suite-hash mismatch."""
    text = gh.read_file(repo, base_ref, BASELINE_PATH)
    if text is None:
        raise RuntimeError("no baseline on the base branch")
    baseline = _load_baseline(text)
    if run.suite_hash != baseline.suite_hash:
        raise RuntimeError(
            f"run suite {run.suite_hash} does not match baseline {baseline.suite_hash}; refusing to accept"
        )
    window = [*baseline.runs, run][-keep:]
    from evalcore.stats import noise_stats

    metrics = sorted({m for item in window for case in item.cases for m in case.scores})
    noise = {m: noise_stats(window, m) for m in metrics if m != "latency"}
    updated = baseline.model_copy(update={"runs": window, "noise": noise})
    payload = updated.model_dump_json()
    gh.write_file(repo, base_ref, BASELINE_PATH, payload, "Accept eval run into the rolling baseline")
    return f"baseline now uses {len(window)} runs"


def _empty_infra(name: str, note: str) -> GateResult:
    return GateResult(
        verdict="warn",
        decider="stats",
        stats_verdict="warn",
        reasoning=note,
        metrics=[],
        base_runs=0,
        pr_runs=0,
        suite_name=name,
        notes=[note],
        infra=True,
    )


def _publish(
    gh: GitHub, state: State, repo: str, pr: int, sha: str, gate: GateResult, runs: list[RunResult]
) -> None:
    markdown = render_markdown(gate, pr=runs or None)
    gh.upsert_comment(repo, pr, scorecard_body(markdown), marker="evalbot-scorecard")
    gh.upsert_check(
        repo,
        sha,
        status="completed",
        conclusion=_conclusion(gate),
        title=headline(gate),
        summary=markdown[:60000],
    )
    detail = _case_detail(runs)
    state.add_run(repo, pr, sha, gate.verdict, gate.infra, headline(gate), markdown, detail)
    if runs:
        state.save_latest_run(repo, pr, runs[-1].model_dump_json())


def _case_detail(runs: list[RunResult]) -> str:
    rows: list[dict[str, object]] = []
    for run in runs:
        for case in run.cases[:40]:
            reasoning = next((score.reasoning for score in case.scores.values() if score.reasoning), "")
            rows.append(
                {
                    "id": case.case_id,
                    "answer": case.response.answer[:500],
                    "contexts": [item.text[:240] for item in (case.response.contexts or [])][:4],
                    "reasoning": reasoning[:400],
                    "delta": "",
                }
            )
    return json.dumps(rows)


def _docs(gh: GitHub, repo: str, ref: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in gh.list_files(repo, ref):
        if not path.endswith((".md", ".mdx", ".txt")):
            continue
        text = gh.read_file(repo, ref, path)
        if text is not None:
            out[path] = text
    return out


def _propose_docs(gh: GitHub, repo: str, pr: int, base_ref: str) -> None:
    pull = gh.pull(repo, pr)
    changed = new_doc_paths(_docs(gh, repo, base_ref), _docs(gh, repo, pull.head))
    if not changed:
        return
    docs = [
        Doc(
            id=path,
            path=path,
            title=path,
            text=_docs(gh, repo, pull.head)[path][:4000],
            line_start=1,
            line_end=1,
        )
        for path in changed
    ]
    gh.upsert_comment(repo, pr, proposal_comment(propose_cases(docs, 3)), marker="evalbot-proposals")


def load_uploaded_run(payload: dict[str, object]) -> RunResult:
    return RunResult.model_validate(payload)
