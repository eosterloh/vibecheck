"""evalbot: generate an eval suite, run it, and gate PRs on real regressions.

Exit codes: 0 pass, 1 fail, 2 warn (with --fail-on warn), 3 infra/config error.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import httpx
import typer
from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn

from . import __version__, llm
from .cache import JudgeCache
from .models import Baseline, GateConfig, HttpTarget, RunResult, Suite
from .report import print_baseline, print_gate, print_run, render_json, render_markdown
from .runner import RunOptions, run_repeated
from .suite_io import (
    MissingEnvError,
    SuiteError,
    dump_yaml,
    literal_secret_findings,
    literal_url_host,
    load_run,
    load_runs_or_baseline,
    load_suite,
    referenced_env_names,
    save_suite,
    suite_hash,
    suite_json_schema,
    validate_file,
    write_json,
)

EXIT_PASS, EXIT_FAIL, EXIT_WARN, EXIT_INFRA = 0, 1, 2, 3
DEFAULT_SUITE = Path(".evals/suite.yaml")
DEFAULT_BASELINE = Path(".evals/baseline.json")
DEFAULT_BODY = '{"question": "{{input}}"}'

app = typer.Typer(
    name="evalbot",
    help="vibecheck eval CLI: generate a suite from your docs, run it against an endpoint, gate real regressions.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"evalbot {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show the evalbot version and exit.",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    """Eval gate CLI for LLM apps (exit codes: 0 pass, 1 fail, 2 warn, 3 infra error)."""


console = Console()
err = Console(stderr=True)

F = TypeVar("F", bound=Callable[..., Any])


def infra_errors[F: Callable[..., Any]](fn: F) -> F:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except typer.Exit:
            raise
        except (
            SuiteError,
            MissingEnvError,
            FileNotFoundError,
            httpx.HTTPError,
            llm.LLMError,
            ValueError,
        ) as e:
            err.print(f"[bold red]error:[/bold red] {e}")
            raise typer.Exit(EXIT_INFRA) from e

    return wrapper  # type: ignore[return-value]


def parse_headers(items: list[str]) -> dict[str, str]:
    out = {}
    for h in items:
        if ":" not in h:
            raise ValueError(f"header must look like 'Name: value', got {h!r}")
        k, v = h.split(":", 1)
        out[k.strip()] = v.strip()
    return out


def _judge_note(model: str) -> str:
    if model == llm.OFFLINE:
        return "judge: offline heuristics (no LLM key found; set OPENAI_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY for LLM judges)"
    return f"judge: {model}"


def _cache(no_cache: bool) -> JudgeCache | None:
    return None if no_cache else JudgeCache()


def _progress() -> Progress:
    return Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=err,
        transient=True,
    )


def _run(suite: Suite, opts: RunOptions, runs: int, desc: str) -> list[RunResult]:
    with _progress() as bar:
        task = bar.add_task(desc, total=len(suite.cases) * runs)

        def cb(i: int, done: int, total: int) -> None:
            bar.update(task, completed=(i - 1) * total + done, description=f"{desc} {i}/{runs}")

        results = asyncio.run(run_repeated(suite, opts, runs, progress=cb))
    for n in opts.notes:
        err.print(f"[yellow]note:[/yellow] {n}")
    return results


def _load_suite_cfg(suite: Path | None) -> tuple[GateConfig, list[str] | None]:
    path = suite or (DEFAULT_SUITE if DEFAULT_SUITE.exists() else None)
    if path is None:
        return GateConfig(), None
    s = load_suite(path)
    return s.gate, s.effective_metrics()


# ---------------------------------------------------------------- probe


@app.command()
@infra_errors
def probe(
    url: str = typer.Option(..., "--url", help="Endpoint URL (${ENV} placeholders allowed)."),
    header: list[str] = typer.Option([], "--header", "-H", help="'Name: value' (repeatable)."),
    body: str = typer.Option(DEFAULT_BODY, "--body", help="Jinja body template; {{input}} is the question."),
    sample_input: str = typer.Option(
        "What can you help me with?", "--input", help="Sample question sent during the probe call."
    ),
    method: str = typer.Option("POST", "--method", help="HTTP method (POST or GET)."),
) -> None:
    """Call the endpoint once and suggest JSONPaths for answer / contexts / doc ids."""
    from .adapters import probe_endpoint

    res = asyncio.run(
        probe_endpoint(
            url, headers=parse_headers(header), body_template=body, sample_input=sample_input, method=method
        )
    )
    if res.error:
        err.print(f"[bold red]probe failed:[/bold red] {res.error}")
        raise typer.Exit(EXIT_INFRA)
    console.print(f"[green]HTTP {res.status_code}[/green] in {res.latency_ms:.0f} ms")
    console.print("[bold]Detected keys[/bold]")
    for k in res.keys[:40]:
        console.print(f"  {k}")
    console.print("[bold]Suggested target[/bold]")
    target = {"kind": "http", "url": url, "body_template": body}
    target.update({k: v for k, v in res.suggestion.items() if v})
    if header:
        target["headers"] = parse_headers(header)  # type: ignore[assignment]
    console.print(dump_yaml({"target": target}), highlight=False)


# ---------------------------------------------------------------- init


@app.command()
@infra_errors
def init(
    docs: list[Path] = typer.Option(
        ..., "--docs", help="Docs files or directories (md, mdx, txt, html, pdf)."
    ),
    url: str | None = typer.Option(None, "--url", help="Endpoint to evaluate; probed to infer JSONPaths."),
    seeds: Path | None = typer.Option(
        None, "--seeds", help="Real user questions (txt one per line, jsonl, csv)."
    ),
    n: int = typer.Option(40, "--n", help="Suite size (clamped to 30-60)."),
    seed: int = typer.Option(7, "--seed", help="Random seed (generation is deterministic per seed)."),
    out: Path = typer.Option(DEFAULT_SUITE, "--out", help="Output path for suite.yaml."),
    name: str | None = typer.Option(None, "--name", help="Suite name (defaults to current directory name)."),
    header: list[str] = typer.Option(
        [], "--header", "-H", help="'Name: value' using ${ENV} placeholders (repeatable)."
    ),
    body: str = typer.Option(DEFAULT_BODY, "--body", help="Jinja request body template."),
    answer_path: str | None = typer.Option(None, "--answer-path", help="JSONPath to the model answer."),
    contexts_path: str | None = typer.Option(
        None, "--contexts-path", help="JSONPath to retrieved context chunks."
    ),
    doc_ids_path: str | None = typer.Option(
        None, "--doc-ids-path", help="JSONPath to retrieved document IDs."
    ),
    backend: str = typer.Option("auto", "--backend", help="Case generator: auto | offline | llm | ragas."),
    gen_model: str = typer.Option("default", "--gen-model", help="LiteLLM model for --backend llm."),
    do_probe: bool = typer.Option(
        True, "--probe/--no-probe", help="Probe --url once to infer response JSONPaths."
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing suite."),
    allow_inline_secrets: bool = typer.Option(
        False,
        "--allow-inline-secrets",
        help="Write literal secret header values into suite.yaml. validate will still flag them.",
    ),
) -> None:
    """Generate a suite from docs (+ seed questions) and write .evals/suite.yaml."""
    from .generate import chunk_files, generate_cases, load_docs, load_seeds

    if out.exists() and not force:
        raise SuiteError(f"{out} already exists (use --force to overwrite)")
    t0 = time.perf_counter()
    files = load_docs([str(d) for d in docs])
    if not files:
        raise SuiteError("no supported docs found (md, mdx, txt, html, pdf)")
    chunks = chunk_files(files)
    seed_qs = load_seeds(seeds) if seeds else []
    with console.status(f"generating ~{n} cases from {len(files)} files ({len(chunks)} chunks)…"):
        cases, report = generate_cases(chunks, seed_qs, n, seed=seed, backend=backend, model=gen_model)

    headers = parse_headers(header)
    secret_findings = literal_secret_findings(headers)
    if secret_findings and not allow_inline_secrets:
        raise SuiteError(
            "refusing to write literal secrets into suite.yaml. Use ${ENV} placeholders "
            "(for example 'Authorization: Bearer ${APP_TOKEN}'). " + " ".join(secret_findings)
        )
    for finding in secret_findings:
        err.print(f"[yellow]warning:[/yellow] {finding}")
    suggestion: dict[str, str | None] = {}
    if url and do_probe and not answer_path:
        from .adapters import probe_endpoint

        res = asyncio.run(probe_endpoint(url, headers=headers, body_template=body))
        if res.error:
            err.print(
                f"[yellow]probe failed ({res.error}); pass --answer-path/--contexts-path explicitly[/yellow]"
            )
        else:
            suggestion = res.suggestion
            console.print(
                f"probed {url}: answer={suggestion.get('answer_path')} contexts={suggestion.get('contexts_path')}"
            )
    target_url = url or "${EVAL_TARGET_URL}"
    declared_env: list[str] = []
    for field in (target_url, *headers.values()):
        for name in referenced_env_names(field):
            if name not in declared_env:
                declared_env.append(name)
    host = literal_url_host(target_url)
    target = HttpTarget(
        url=target_url,
        headers=headers,
        body_template=body,
        answer_path=answer_path or suggestion.get("answer_path") or "$.answer",
        contexts_path=contexts_path or suggestion.get("contexts_path"),
        doc_ids_path=doc_ids_path or suggestion.get("doc_ids_path"),
        allowed_env=declared_env,
        allowed_hosts=[host] if host else [],
    )
    suite = Suite(name=name or Path.cwd().name, target=target, cases=cases, meta=report.to_meta())
    if not target.contexts_path:
        suite.metrics = [m for m in suite.metrics if m not in ("faithfulness", "context_recall")]
        suite.gate.gated = [m for m in suite.gate.gated if m != "faithfulness"]
        err.print("[yellow]no contexts path: faithfulness and context_recall disabled[/yellow]")
    elif "context_recall" in suite.metrics and "context_recall" not in suite.gate.gated:
        # With retrieved contexts available, a retrieval regression is a real regression for a RAG app.
        suite.gate.gated = [*suite.gate.gated, "context_recall"]
    save_suite(suite, out)
    origins = Counter(c.origin for c in cases)
    console.print(
        f"[green]wrote {out}[/green]: {len(cases)} cases ({', '.join(f'{k} {v}' for k, v in origins.items())})"
    )
    dropped = len(report.dropped)
    if dropped:
        console.print(f"[dim]dropped {dropped} candidates (dedup/quality)[/dim]")
    for note in report.notes:
        console.print(f"[dim]note: {note}[/dim]")
    console.print(
        f"[dim]generator {report.generator} · model {report.gen_model} · wall {time.perf_counter() - t0:.1f}s · "
        f"cost ${report.cost_usd:.4f}[/dim]"
    )


# ---------------------------------------------------------------- run / baseline / compare


@app.command()
@infra_errors
def run(
    suite: Path = typer.Option(DEFAULT_SUITE, "--suite", help="Path to suite.yaml."),
    target_url: str | None = typer.Option(
        None, "--target-url", help="Override target.url (e.g. a preview deploy)."
    ),
    runs: int = typer.Option(1, "--runs", help="Number of times to execute the suite."),
    concurrency: int | None = typer.Option(None, "--concurrency", help="Max in-flight target requests."),
    out: Path | None = typer.Option(None, "--out", help="RunResult JSON (or a directory when --runs > 1)."),
    judge: str | None = typer.Option(None, "--judge", help="default | strict | offline | <litellm model>"),
    samples: int | None = typer.Option(None, "--samples", help="Judge samples per case (k)."),
    label: str = typer.Option("run", "--label", help="Run label prefix for output filenames."),
    allow_python: bool = typer.Option(
        False, "--allow-python", help="Run imported python graders (sandboxed)."
    ),
    no_cache: bool = typer.Option(False, "--no-cache", help="Bypass the SQLite judge cache."),
) -> None:
    """Run the suite and write RunResult JSON."""
    s = load_suite(suite)
    opts = RunOptions(
        judge_model=judge,
        samples=samples,
        concurrency=concurrency,
        target_url=target_url,
        allow_python=allow_python,
        label=label,
        cache=_cache(no_cache),
    )
    err.print(f"[dim]{_judge_note(llm.resolve_model(judge or s.judge.model))}[/dim]")
    results = _run(s, opts, runs, "running")
    for i, r in enumerate(results):
        if out is None:
            path = Path(".evals/runs") / f"{r.run_id}.json"
        elif runs > 1:
            path = out / f"{label}-{i + 1}.json"
        else:
            path = out
        write_json(r, path)
        print_run(console, r, s.effective_metrics())
        console.print(f"[dim]→ {path}[/dim]")


def _make_baseline(runs: list[RunResult], metrics: list[str]) -> Baseline:
    from .stats import noise_stats

    noise = {m: noise_stats(runs, m) for m in metrics if m != "latency" and any(r.values(m) for r in runs)}
    return Baseline(suite_name=runs[0].suite_name, suite_hash=runs[0].suite_hash, runs=runs, noise=noise)


@app.command()
@infra_errors
def baseline(
    suite: Path = typer.Option(DEFAULT_SUITE, "--suite", help="Path to suite.yaml."),
    target_url: str | None = typer.Option(None, "--target-url", help="Override target.url for baseline."),
    runs: int | None = typer.Option(None, "--runs", help="Number of baseline runs (default 3)."),
    out: Path = typer.Option(DEFAULT_BASELINE, "--out", help="Output path for baseline.json."),
    from_run: list[Path] = typer.Option(
        [], "--from-run", help="Build from existing RunResult files instead."
    ),
    concurrency: int | None = typer.Option(None, "--concurrency", help="Max in-flight target requests."),
    judge: str | None = typer.Option(None, "--judge", help="default | strict | offline | <litellm model>"),
    allow_python: bool = typer.Option(
        False, "--allow-python", help="Run imported python graders (sandboxed)."
    ),
    no_cache: bool = typer.Option(False, "--no-cache", help="Bypass the SQLite judge cache."),
) -> None:
    """Run the suite N times on main and store runs + noise stats in baseline.json."""
    s = load_suite(suite)
    if from_run:
        results = [load_run(p) for p in from_run]
    else:
        n = runs or s.gate.baseline_runs
        opts = RunOptions(
            judge_model=judge,
            concurrency=concurrency,
            target_url=target_url,
            allow_python=allow_python,
            label="baseline",
            cache=_cache(no_cache),
        )
        err.print(f"[dim]{_judge_note(llm.resolve_model(judge or s.judge.model))}[/dim]")
        results = _run(s, opts, n, "baseline run")
    b = _make_baseline(results, s.effective_metrics())
    write_json(b, out)
    print_baseline(console, b)
    console.print(
        f"[green]wrote {out}[/green] [dim]({len(results)} runs · wall {sum(r.wall_time_s for r in results):.1f}s · "
        f"cost ${sum(r.cost_usd for r in results):.4f})[/dim]"
    )


def _emit(gate: Any, fmt: str, out: Path | None, pr: list[RunResult]) -> None:
    if fmt == "json":
        text = render_json(gate)
    elif fmt == "md":
        text = render_markdown(gate, pr=pr)
    else:
        print_gate(console, gate)
        text = render_markdown(gate, pr=pr)
    if fmt in ("json", "md"):
        console.print(text, markup=False, highlight=False, soft_wrap=True)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_json(gate) if out.suffix == ".json" else render_markdown(gate, pr=pr))


@app.command()
@infra_errors
def compare(
    run: list[Path] = typer.Option(..., "--run", help="PR RunResult JSON (repeat for reruns)."),
    baseline: Path = typer.Option(DEFAULT_BASELINE, "--baseline", help="Path to baseline.json."),
    suite: Path | None = typer.Option(
        None, "--suite", help="For gate config + metric list (default .evals/suite.yaml)."
    ),
    fmt: str = typer.Option("table", "--format", help="Output format: table | md | json."),
    fail_on: str = typer.Option("fail", "--fail-on", help="Non-zero exit threshold: fail | warn."),
    decider: str | None = typer.Option(
        None, "--decider", help="auto | stats | jev (overrides suite gate.decider)."
    ),
    out: Path | None = typer.Option(None, "--out", help="Write the md/json scorecard here."),
    seed: int = typer.Option(0, "--seed", help="Bootstrap RNG seed."),
) -> None:
    """Gate PR run(s) against the baseline and print the scorecard."""
    from .stats.jev import JevGate

    base_runs = load_runs_or_baseline([baseline])
    pr_runs = load_runs_or_baseline(list(run))
    cfg, metrics = _load_suite_cfg(suite)
    if decider:
        cfg = cfg.model_copy(update={"decider": decider})
    gate = JevGate().decide(base_runs, pr_runs, cfg, metrics=metrics, seed=seed)
    _emit(gate, fmt, out, pr_runs)
    raise typer.Exit(gate.exit_code("warn" if fail_on == "warn" else "fail"))


@app.command()
@infra_errors
def check(
    suite: Path = typer.Option(DEFAULT_SUITE, "--suite", help="Path to suite.yaml."),
    baseline: Path = typer.Option(DEFAULT_BASELINE, "--baseline", help="Path to baseline.json."),
    target_url: str | None = typer.Option(None, "--target-url", help="Override target.url for PR build."),
    fmt: str = typer.Option("table", "--format", help="Output format: table | md | json."),
    fail_on: str = typer.Option("fail", "--fail-on", help="Non-zero exit threshold: fail | warn."),
    out: Path | None = typer.Option(None, "--out", help="Write the md/json scorecard here."),
    save_runs: Path | None = typer.Option(None, "--save-runs", help="Directory for the PR RunResult files."),
    rerun: bool = typer.Option(
        True, "--rerun/--no-rerun", help="Auto-rerun once when the verdict is borderline."
    ),
    judge: str | None = typer.Option(None, "--judge", help="default | strict | offline | <litellm model>"),
    concurrency: int | None = typer.Option(None, "--concurrency", help="Max in-flight target requests."),
    allow_python: bool = typer.Option(
        False, "--allow-python", help="Run imported python graders (sandboxed)."
    ),
    no_cache: bool = typer.Option(False, "--no-cache", help="Bypass the SQLite judge cache."),
) -> None:
    """Run once against a PR target, gate it, and rerun once if borderline (run + compare in one step)."""
    from .stats.jev import JevGate

    s = load_suite(suite)
    base_runs = load_runs_or_baseline([baseline])
    opts = RunOptions(
        judge_model=judge,
        concurrency=concurrency,
        target_url=target_url,
        allow_python=allow_python,
        label="pr",
        cache=_cache(no_cache),
    )
    err.print(f"[dim]{_judge_note(llm.resolve_model(judge or s.judge.model))}[/dim]")
    pr_runs = _run(s, opts, 1, "PR run")
    gate = JevGate().decide(base_runs, pr_runs, s.gate, metrics=s.effective_metrics())
    if gate.borderline and rerun:
        err.print("[yellow]borderline: rerunning the PR once to tighten the interval[/yellow]")
        pr_runs += _run(s, opts, 1, "PR rerun")
        gate = JevGate().decide(base_runs, pr_runs, s.gate, metrics=s.effective_metrics())
        gate = gate.model_copy(
            update={"notes": [*gate.notes, "auto-rerun: borderline after 1 PR run, decided on 2"]}
        )
    if save_runs:
        for r in pr_runs:
            write_json(r, save_runs / f"{r.run_id}.json")
    _emit(gate, fmt, out, pr_runs)
    console.print(
        f"[dim]PR wall {sum(r.wall_time_s for r in pr_runs):.1f}s · cost ${sum(r.cost_usd for r in pr_runs):.4f}[/dim]"
    )
    raise typer.Exit(gate.exit_code("warn" if fail_on == "warn" else "fail"))


@app.command()
@infra_errors
def accept(
    run: Path = typer.Option(..., "--run", help="RunResult to pin into the rolling baseline."),
    baseline: Path = typer.Option(DEFAULT_BASELINE, "--baseline", help="Path to baseline.json."),
    suite: Path | None = typer.Option(None, "--suite", help="Path to suite.yaml for gate config."),
    keep: int | None = typer.Option(None, "--keep", help="Window size (default gate.baseline_runs)."),
) -> None:
    """Accept a run as the new baseline (rolling window of the last N main runs)."""
    cfg, metrics = _load_suite_cfg(suite)
    b = Baseline.model_validate_json(baseline.read_text())
    r = load_run(run)
    if r.suite_hash != b.suite_hash:
        raise SuiteError(
            f"run is for suite version {r.suite_hash}, baseline is {b.suite_hash}: the baseline is frozen per suite "
            "version; run `evalbot baseline` to start a new one"
        )
    window = [*b.runs, r][-(keep or cfg.baseline_runs) :]
    nb = _make_baseline(window, metrics or sorted({m for x in window for c in x.cases for m in c.scores}))
    write_json(nb, baseline)
    console.print(
        f"[green]baseline now uses {len(window)} runs[/green] ({', '.join(x.run_id for x in window)})"
    )


# ---------------------------------------------------------------- import / calibrate / validate


@app.command("import-openai")
@infra_errors
def import_openai(
    eval_id: list[str] = typer.Option([], "--eval-id", help="OpenAI eval id (repeatable)."),
    all_evals: bool = typer.Option(False, "--all", help="Import every eval in the project."),
    from_file: Path | None = typer.Option(
        None, "--from-file", help="Exported eval bundle JSON instead of the API."
    ),
    include_runs: bool = typer.Option(
        True, "--include-runs/--no-include-runs", help="Attach recorded run outputs + scores."
    ),
    allow_python: bool = typer.Option(
        False, "--allow-python", help="Map python graders (run sandboxed, opt-in)."
    ),
    out: Path = typer.Option(DEFAULT_SUITE, "--out", help="Output path for generated suite.yaml."),
) -> None:
    """Convert OpenAI evals into suite.yaml + MIGRATION_REPORT.md. The API key is used in-process only."""
    from .importers.openai import import_file, import_live, write_outputs

    if from_file:
        results = import_file(from_file, allow_python=allow_python, include_runs=include_runs)
    else:
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise SuiteError("OPENAI_API_KEY is not set (or use --from-file with an exported bundle)")
        if not eval_id and not all_evals:
            raise SuiteError("pass --eval-id <id> (repeatable) or --all")
        results = asyncio.run(
            import_live(
                key,
                eval_ids=list(eval_id) or None,
                all_evals=all_evals,
                include_runs=include_runs,
                allow_python=allow_python,
            )
        )
    for res in results:
        dest = out if len(results) == 1 else out.parent / res.suite.name / out.name
        suite_path, report_path = write_outputs(res, dest)
        console.print(
            f"[green]{res.suite.name}[/green]: {len(res.suite.cases)} cases · mapped {len(res.mapped)} · "
            f"approximated {len(res.approximated)} · unmapped {len(res.unmapped)} → {suite_path}, {report_path}"
        )
        for name, why in res.unmapped:
            console.print(f"  [yellow]unmapped[/yellow] {name}: {why}")


@app.command()
@infra_errors
def calibrate(
    labels: Path = typer.Option(
        Path("core/calibration/labels.jsonl"), "--labels", help="Hand-labelled calibration JSONL."
    ),
    judge: str = typer.Option("default", "--judge", help="Judge model: default | strict | offline."),
    samples: int = typer.Option(2, "--samples", help="Judge samples per case (k)."),
    out: Path = typer.Option(
        Path("core/calibration/REPORT.md"), "--out", help="Report markdown output path."
    ),
    check: bool = typer.Option(
        False,
        "--check",
        help="Exit 1 when faithfulness/correctness kappa or injection detection miss targets.",
    ),
) -> None:
    """Score hand-labelled cases with the judge; report accuracy, Cohen's κ, Spearman, injection detection."""
    from .calibration import run_calibration, target_failures

    model = llm.resolve_model(judge)
    err.print(f"[dim]{_judge_note(model)}[/dim]")
    report = asyncio.run(run_calibration(labels, model, samples=samples))
    out.write_text(report.markdown)
    console.print(report.markdown, markup=False, highlight=False)
    console.print(f"[green]wrote {out}[/green]")
    if check:
        missed = target_failures(report)
        if missed:
            for item in missed:
                err.print(f"[bold red]below target:[/bold red] {item}")
            raise typer.Exit(1)


@app.command()
def validate(
    path: Path = typer.Argument(DEFAULT_SUITE),
    schema_out: Path | None = typer.Option(None, "--schema-out", help="Also export the JSON schema here."),
) -> None:
    """Schema-check a suite.yaml."""
    suite, problems = validate_file(path)
    if schema_out:
        schema_out.write_text(json.dumps(suite_json_schema(), indent=2))
        console.print(f"[dim]schema → {schema_out}[/dim]")
    if suite is None:
        for p in problems:
            err.print(f"[bold red]invalid:[/bold red] {p}")
        raise typer.Exit(EXIT_INFRA)
    origins = Counter(c.origin for c in suite.cases)
    secret_findings = [p for p in problems if "literal secret" in p]
    if secret_findings:
        err.print(
            f"[bold red]literal secrets[/bold red] {path}: header values must be ${{ENV}} placeholders, not raw tokens"
        )
    else:
        console.print(
            f"[green]valid[/green] {path}: {len(suite.cases)} cases "
            f"({', '.join(f'{k} {v}' for k, v in origins.items())}), "
            f"metrics {', '.join(suite.effective_metrics())}, version {suite_hash(suite)}"
        )
    for p in problems:
        style = "bold red" if p in secret_findings else "yellow"
        label = "secret" if p in secret_findings else "warning"
        console.print(f"[{style}]{label}:[/{style}] {p}")
    if secret_findings:
        raise typer.Exit(EXIT_INFRA)


@app.command()
def schema() -> None:
    """Print the JSON schema for suite.yaml."""
    console.print_json(json.dumps(suite_json_schema()))


if __name__ == "__main__":
    app()
