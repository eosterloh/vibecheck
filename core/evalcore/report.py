"""Scorecards: markdown (PR comment), JSON, and rich terminal tables."""

from __future__ import annotations

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from .metrics.latency import latency_summary
from .models import Baseline, GateResult, MetricVerdict, RunResult

_HEADLINE = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}
_STYLE = {"pass": "green", "warn": "yellow", "fail": "bold red"}


def _label(v: MetricVerdict) -> str:
    if v.verdict == "fail":
        return "FAIL · real regression"
    if v.verdict == "warn":
        return "warn" + (" (warn-only)" if not v.gated else "")
    if v.improved:
        return "pass · improved"
    return "pass · within noise" if abs(v.delta) > 1e-9 else "pass"


def _fmt_delta(v: MetricVerdict) -> str:
    if v.metric == "latency":
        return f"{v.delta:+.0f} ms".replace("-", "−")
    return f"{v.delta:+.3f}".replace("-", "−")


def _fmt_ci(v: MetricVerdict) -> str:
    if v.metric == "latency":
        return f"×{v.ci_low:.2f} … ×{v.ci_high:.2f}"
    return f"{v.ci_low:+.3f} … {v.ci_high:+.3f}".replace("-", "−")


def _fmt_val(v: MetricVerdict, x: float) -> str:
    return f"{x:.0f} ms" if v.metric == "latency" else f"{x:.3f}"


def _metric_name(v: MetricVerdict) -> str:
    if v.metric == "latency":
        return "latency p95"
    return v.metric + (" (gated)" if v.gated else "")


def headline(gate: GateResult) -> str:
    fails = [m.metric for m in gate.metrics if m.verdict == "fail"]
    warns = [m.metric for m in gate.metrics if m.verdict == "warn"]
    if gate.verdict == "fail":
        what = (
            f"{len(fails)} real regression{'s' if len(fails) != 1 else ''}: {', '.join(fails)}"
            if fails
            else gate.reasoning
        )
    elif gate.verdict == "warn":
        what = f"check {', '.join(warns)}" if warns else gate.reasoning
    else:
        what = "no real regressions"
    return f"{_HEADLINE[gate.verdict]} — {what}"


def _case_reasoning(pr: list[RunResult] | None, metric: str, case_id: str) -> str:
    if not pr:
        return ""
    for run in pr:
        for c in run.cases:
            if c.case_id == case_id and metric in c.scores:
                return c.scores[metric].reasoning
            if c.case_id == case_id and metric == "latency":
                return f"{c.response.latency_ms:.0f} ms"
    return ""


def letter_grade(gate: GateResult) -> str:
    """A single letter for the comment and the README badge. I means the comparison is not valid."""
    if gate.infra:
        return "I"
    if gate.verdict == "fail":
        return "F"
    if gate.verdict == "warn":
        return "C"
    if any(metric.improved for metric in gate.metrics):
        return "A"
    return "B"


_GRADE_LINE = {
    "plain": {
        "A": "Improved, above the noise.",
        "B": "Within noise.",
        "C": "Warning, not a clear fail.",
        "F": "Real regression.",
        "I": "Infra error, not a pass.",
    },
    "direct": {
        "A": "Improved.",
        "B": "No regression.",
        "C": "Warning.",
        "F": "Blocked.",
        "I": "Not a real result.",
    },
    "calm": {
        "A": "Looking good.",
        "B": "Holding steady.",
        "C": "Worth a look.",
        "F": "This one slipped.",
        "I": "We could not compare this run.",
    },
}


def grade_line(gate: GateResult, tone: str = "plain") -> str:
    voice = _GRADE_LINE.get(tone, _GRADE_LINE["plain"])
    grade = letter_grade(gate)
    return f"**Grade {grade}.** {voice[grade]}"


def badge_markdown(gate: GateResult) -> str:
    if gate.infra:
        label, color = "infra", "lightgrey"
    elif gate.verdict == "fail":
        label, color = "fail", "red"
    elif gate.verdict == "warn":
        label, color = "warn", "yellow"
    else:
        label, color = "pass", "brightgreen"
    return f"![eval](https://img.shields.io/badge/eval-{label}-{color})"


def render_markdown(gate: GateResult, *, pr: list[RunResult] | None = None, tone: str = "plain") -> str:
    lines = [f"## evalbot: {headline(gate)}", "", grade_line(gate, tone), ""]
    decided = "jev" if gate.decider == "jev" else "stats rule"
    conf = f" · confidence {gate.confidence:.2f}" if gate.confidence is not None else ""
    lines.append(
        f"**{gate.suite_name}** · PR ({gate.pr_runs} run{'s' if gate.pr_runs != 1 else ''}) vs baseline "
        f"({gate.base_runs} runs) · decided by {decided}{conf}"
    )
    if gate.infra:
        lines.append("")
        lines.append(
            "**Infra error (exit 3).** Missing or incomparable data, so this comparison is not a pass."
        )
    lines += [
        "",
        "| Metric | Baseline | PR | Δ | 95% CI | Noise floor | Verdict |",
        "|---|---:|---:|---:|---|---:|---|",
    ]
    for v in gate.metrics:
        floor = "—" if v.metric == "latency" else f"{v.noise_floor:.3f}"
        verdict = _label(v)
        if v.verdict == "fail":
            verdict = f"**{verdict}**"
        lines.append(
            f"| {_metric_name(v)} | {_fmt_val(v, v.base_mean)} | {_fmt_val(v, v.pr_mean)} | {_fmt_delta(v)} | "
            f"{_fmt_ci(v)} | {floor} | {verdict} |"
        )
    flagged = [v for v in gate.metrics if v.verdict != "pass"]
    if flagged:
        lines += ["", "### What changed"]
        for v in flagged:
            lines.append(f"- **{v.metric}** ({v.verdict}): {v.reasoning}")
            for c in v.cited_cases[:3]:
                why = _case_reasoning(pr, v.metric, c.case_id)
                if v.metric == "latency":
                    change = f"{c.base:.0f} → {c.pr:.0f} ms"
                else:
                    change = f"{c.base:.2f} → {c.pr:.2f}"
                lines.append(f"  - `{c.case_id}` {change}" + (f" — {why}" if why else ""))
    improved = [v.metric for v in gate.metrics if v.improved]
    if improved:
        lines += ["", f"Improved: {', '.join(improved)}."]
    lines += [
        "",
        "<sub>Real vs noise: a metric fails only when the drop is larger than both the minimum effect and twice the "
        "measured noise floor (3 baseline runs + judge self-consistency) and the paired-bootstrap CI is entirely below "
        "zero.</sub>",
    ]
    if gate.borderline and gate.verdict != "fail":
        if gate.pr_runs < 2:
            lines.append(
                "<sub>Borderline: the CI crosses the fail threshold; a second PR run is recommended.</sub>"
            )
        else:
            lines.append(
                f"<sub>Still borderline after {gate.pr_runs} PR runs: the CI straddles the fail threshold, "
                "so it is reported as a warning, not a failure.</sub>"
            )
    if gate.notes:
        # A bare ">" between notes keeps each one its own paragraph instead of merging into one line.
        lines += ["", "\n>\n".join(f"> {n}" for n in gate.notes)]
    return "\n".join(lines) + "\n"


def render_json(gate: GateResult) -> str:
    return gate.model_dump_json(indent=2)


def _fmt_ci_short(v: MetricVerdict) -> str:
    if v.metric == "latency":
        return f"×{v.ci_low:.1f}…×{v.ci_high:.1f}"
    return f"{v.ci_low:+.2f}…{v.ci_high:+.2f}".replace("-", "−")


def print_gate(console: Console, gate: GateResult) -> None:
    gated = [v.metric for v in gate.metrics if v.gated]
    runs = f"{gate.pr_runs} run{'s' if gate.pr_runs != 1 else ''}"
    table = Table(
        title=f"{gate.suite_name}: PR ({runs}) vs baseline ({gate.base_runs} runs)",
        title_justify="left",
        caption=f"gated: {', '.join(gated)}" if gated else None,
        caption_justify="left",
        box=box.SIMPLE_HEAD,
        padding=(0, 1, 0, 0),
        show_edge=False,
    )
    for col, just in [
        ("Metric", "left"),
        ("Base", "right"),
        ("PR", "right"),
        ("Δ", "right"),
        ("95% CI", "left"),
        ("Floor", "right"),
        ("Verdict", "left"),
    ]:
        # Numbers never wrap; on narrow terminals (CI logs are often 80 columns) the name and verdict wrap.
        table.add_column(col, justify=just, no_wrap=col not in ("Metric", "Verdict"))  # type: ignore[arg-type]
    for v in gate.metrics:
        floor = "—" if v.metric == "latency" else f"{v.noise_floor:.3f}"
        table.add_row(
            "latency p95" if v.metric == "latency" else v.metric,
            _fmt_val(v, v.base_mean),
            _fmt_val(v, v.pr_mean),
            _fmt_delta(v),
            _fmt_ci_short(v),
            floor,
            Text(
                _label(v),
                style=_STYLE[v.verdict] if v.verdict != "pass" else ("cyan" if v.improved else "green"),
            ),
        )
    console.print(table)
    if gate.infra:
        console.print("[bold red]infra error (exit 3)[/bold red]: missing or incomparable data, not a pass")
    decided = "jev" if gate.decider == "jev" else "stats rule"
    console.print(
        Text(headline(gate), style=_STYLE[gate.verdict]), Text(f"  (decided by {decided})", style="dim")
    )
    for v in gate.metrics:
        if v.verdict != "pass":
            console.print(f"  [bold]{v.metric}[/bold]: {v.reasoning}")
            for c in v.cited_cases[:3]:
                change = (
                    f"{c.base:.0f} → {c.pr:.0f} ms" if v.metric == "latency" else f"{c.base:.2f} → {c.pr:.2f}"
                )
                console.print(f"    [dim]{c.case_id}[/dim] {change}")
    for n in gate.notes:
        console.print(f"[dim]note: {n}[/dim]")


def print_run(console: Console, run: RunResult, metrics: list[str]) -> None:
    summary = run.summary(metrics)
    table = Table(title=f"{run.suite_name} · {run.run_id}", title_justify="left")
    table.add_column("Metric")
    table.add_column("Mean", justify="right")
    table.add_column("Cases", justify="right")
    for m in metrics:
        if m == "latency":
            lat = latency_summary(run)
            if lat:
                table.add_row(
                    "latency p50 / p95",
                    f"{lat['p50_ms']:.0f} / {lat['p95_ms']:.0f} ms",
                    str(len(run.values("latency"))),
                )
            continue
        val = summary.get(m)
        table.add_row(m, "—" if val is None else f"{val:.3f}", str(len(run.values(m))))
    console.print(table)
    errors = int(summary.get("errors") or 0)
    judge_errors = sum(len(c.judge_errors) for c in run.cases)
    console.print(
        f"[dim]{len(run.cases)} cases · {errors} target errors · {judge_errors} judge errors · judge {run.judge_model} · "
        f"wall {run.wall_time_s:.1f}s · cost ${run.cost_usd:.4f}[/dim]"
    )


def print_baseline(console: Console, baseline: Baseline) -> None:
    table = Table(
        title=f"Baseline for {baseline.suite_name} ({len(baseline.runs)} runs)", title_justify="left"
    )
    for col in ("Metric", "Run means", "Run SD", "Judge SD", "Noise floor (2σ)"):
        table.add_column(col, justify="left" if col in ("Metric", "Run means") else "right")
    for m, n in baseline.noise.items():
        table.add_row(
            m,
            ", ".join(f"{x:.3f}" for x in n.run_means),
            f"{n.run_sd:.4f}",
            f"{n.judge_sd:.4f}",
            f"{n.floor:.4f}",
        )
    console.print(table)
    lat = [latency_summary(r) for r in baseline.runs]
    if lat and all(lat):
        console.print(f"[dim]latency p95 per run: {', '.join(f'{x["p95_ms"]:.0f} ms' for x in lat)}[/dim]")
