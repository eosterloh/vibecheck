"""Read a repo, find the endpoint, probe it, generate a suite, run the baseline, open one PR.

A human is pinged only when the agent cannot proceed. That ping is a single comment or issue
with the exact reply that unblocks it.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from evalcore.adapters.http import probe_endpoint
from evalcore.generate import chunk_files, generate_cases, load_docs, load_seeds
from evalcore.llm import OFFLINE, resolve_model
from evalcore.models import HttpTarget, JudgeConfig, Suite
from evalcore.runner import RunOptions, run_repeated
from evalcore.stats import noise_stats
from evalcore.suite_io import save_suite, write_json

from .discover import discover, doc_paths
from .github import GitHub
from .messages import ASK_DOCS, ASK_ENDPOINT, ASK_PROBE, ASK_URL, ASK_WHICH, blocked_body
from .ssrf import SsrfError, check_outbound
from .state import State

SETUP_BRANCH = "evalbot/setup"
SUITE_PATH = ".evals/suite.yaml"
BASELINE_PATH = ".evals/baseline.json"


@dataclass
class SetupResult:
    status: Literal["pr_opened", "blocked"]
    pr: int | None
    reason: str
    ask: str


def _materialize(files: dict[str, str], root: Path) -> None:
    for path, content in files.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)


async def run_setup(
    gh: GitHub,
    state: State,
    *,
    repo: str,
    ref: str,
    target_url: str | None,
    allow_private: bool,
    baseline_runs: int = 3,
    n_cases: int = 30,
    pr_number: int | None = None,
) -> SetupResult:
    existing = [p for p in gh.pulls(repo) if p.head == SETUP_BRANCH and not p.merged]
    if existing:
        return SetupResult("pr_opened", existing[0].number, "setup PR already open", "")

    state.add_event(repo, f"reading {ref}")
    files = {
        path: text for path in gh.list_files(repo, ref) if (text := gh.read_file(repo, ref, path)) is not None
    }
    candidates = discover(files)
    if not candidates:
        return _blocked(
            gh, state, repo, pr_number, "No HTTP endpoint for an LLM app was found.", ASK_ENDPOINT
        )
    if len(candidates) > 1:
        listing = "\n".join(f"- {item.reason}" for item in candidates)
        return _blocked(
            gh,
            state,
            repo,
            pr_number,
            "More than one endpoint looks like the app.",
            f"{ASK_WHICH}\n\n{listing}",
        )
    if not target_url:
        return _blocked(gh, state, repo, pr_number, "There is no reachable preview URL yet.", ASK_URL)
    try:
        check_outbound(target_url, allow_private=allow_private)
    except SsrfError as exc:
        return _blocked(gh, state, repo, pr_number, f"The preview URL was refused: {exc}", ASK_URL)

    docs = doc_paths(files)
    if not docs:
        return _blocked(gh, state, repo, pr_number, "No documentation files were found.", ASK_DOCS)

    endpoint = candidates[0]
    state.add_event(repo, f"found {endpoint.reason}")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _materialize({path: files[path] for path in docs}, root)
        seed_file = root / "seeds.txt"
        seeds_text = files.get("seeds.txt") or files.get(".evals/seeds.txt")
        seeds = []
        if seeds_text:
            seed_file.write_text(seeds_text)
            seeds = load_seeds(seed_file)
        chunks = chunk_files(load_docs([str(root)]))
        if not chunks:
            return _blocked(gh, state, repo, pr_number, "Docs were present but produced no chunks.", ASK_DOCS)
        probe = await probe_endpoint(target_url, body_template=endpoint.body_template)
        if probe.error or not probe.suggestion.get("answer_path"):
            detail = probe.error or "the response had no obvious answer field"
            return _blocked(gh, state, repo, pr_number, f"Probing {target_url} failed: {detail}", ASK_PROBE)

        cases, report = generate_cases(chunks, seeds, n_cases, seed=7, backend="offline")
        judge_name = resolve_model("default")
        if judge_name == OFFLINE:
            judge_name = "offline"
        answer_path = probe.suggestion.get("answer_path") or "$.answer"
        suite = Suite(
            name=repo.split("/")[-1],
            target=HttpTarget(
                url="${EVAL_TARGET_URL}",
                body_template=endpoint.body_template,
                answer_path=answer_path,
                contexts_path=probe.suggestion.get("contexts_path"),
                doc_ids_path=probe.suggestion.get("doc_ids_path"),
                # The host, not the suite, picks the preview URL and checks it for SSRF.
                # Pinning the setup host would reject the next preview's hostname.
                allowed_env=["EVAL_TARGET_URL"],
            ),
            judge=JudgeConfig(model=judge_name, samples=1 if judge_name == "offline" else 2),
            cases=cases,
            meta={**report.to_meta(), "endpoint": endpoint.reason, "setup": "agent"},
        )
        if (
            suite.target.kind == "http"
            and suite.target.contexts_path
            and "context_recall" not in suite.gate.gated
        ):
            suite.gate.gated = [*suite.gate.gated, "context_recall"]
        suite.gate.baseline_runs = baseline_runs
        save_suite(suite, root / "suite.yaml")
        opts = RunOptions(judge_model=judge_name, target_url=target_url, label="baseline")
        runs = await run_repeated(suite, opts, baseline_runs)
        metrics = suite.effective_metrics()
        noise = {
            m: noise_stats(runs, m) for m in metrics if m != "latency" and any(r.values(m) for r in runs)
        }
        from evalcore.models import Baseline

        baseline = Baseline(suite_name=suite.name, suite_hash=runs[0].suite_hash, runs=runs, noise=noise)
        write_json(baseline, root / "baseline.json")
        suite_text = (root / "suite.yaml").read_text()
        baseline_text = (root / "baseline.json").read_text()

    gh.branch_from(repo, SETUP_BRANCH, ref)
    gh.write_file(repo, SETUP_BRANCH, SUITE_PATH, suite_text, "Add eval suite")
    gh.write_file(repo, SETUP_BRANCH, BASELINE_PATH, baseline_text, "Add eval baseline")
    body = (
        "The setup agent read this repo and opened a suite. No eval code was required.\n\n"
        f"- Endpoint: {endpoint.reason}\n"
        f"- Answer path: `{answer_path}`\n"
        f"- Cases: {len(cases)}\n"
        f"- Baseline runs: {baseline_runs}\n"
        f"- Judge: `{judge_name}`\n\n"
        "The suite URL is `${EVAL_TARGET_URL}`. Preview deploys supply that URL, and the host "
        "checks it before calling. A pull request cannot retarget the gate by editing the suite, "
        "because the gate loads `.evals/suite.yaml` from the base branch. Merge this PR to start gating.\n"
    )
    pull = gh.open_pull(
        repo,
        title="Add eval suite",
        head=SETUP_BRANCH,
        base=ref,
        body=body,
    )
    state.add_event(repo, f"opened setup pull request #{pull.number} with {len(cases)} cases")
    state.resolve_blocked(repo)
    return SetupResult("pr_opened", pull.number, "setup PR opened", "")


def _blocked(gh: GitHub, state: State, repo: str, pr: int | None, reason: str, ask: str) -> SetupResult:
    body = blocked_body(reason, ask)
    if pr is not None:
        gh.upsert_comment(repo, pr, body, marker="evalbot-blocked")
    else:
        # One issue, not a thread of them.
        already = [item for item in state.inbox() if item.repo == repo and not item.resolved]
        if not already:
            gh.open_issue(repo, title="Eval setup is blocked on you", body=body)
    state.add_event(repo, f"blocked: {reason}")
    state.add_blocked(repo, pr, reason, ask)
    return SetupResult("blocked", pr, reason, ask)
