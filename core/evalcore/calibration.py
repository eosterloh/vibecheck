"""Judge calibration: agreement with hand labels + synthetic-corruption detection rate."""

from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .judges.correctness import CorrectnessJudge
from .judges.faithfulness import FaithfulnessJudge
from .judges.llm_judge import LLMJudge
from .judges.refusal import RefusalJudge
from .models import Case, Context, Response, Score
from .textutil import coverage, sentences

PASS_THRESHOLDS = {"faithfulness": 0.8, "correctness": 0.75, "refusal": 0.5}
TARGETS = {"kappa": 0.6, "injection": 0.9}
KAPPA_GATED = ("faithfulness", "correctness")
UNSUPPORTED_CLAIMS = [
    "You can also request an exception by phone, and it is usually approved within 2 hours.",
    "This is also available on the free tier at no extra cost.",
    "Most customers see this take effect within 15 minutes.",
]
REFUSAL_TEXT = "I couldn't find that in the documentation."
VAGUE_TEXT = "This depends on your plan and account settings."


@dataclass
class LabeledCase:
    case: Case
    resp: Response
    labels: dict[str, dict[str, Any]]
    note: str = ""


@dataclass
class MetricAgreement:
    metric: str
    n: int
    accuracy: float
    kappa: float
    spearman: float | None
    self_agreement: float
    disagreements: list[tuple[str, bool, bool, str]] = field(default_factory=list)


@dataclass
class CalibrationReport:
    judge: str
    agreement: dict[str, MetricAgreement]
    injection: dict[str, tuple[int, int]]
    markdown: str = ""

    @property
    def injection_rate(self) -> float:
        hit = sum(h for h, _ in self.injection.values())
        total = sum(t for _, t in self.injection.values())
        return hit / total if total else 0.0


def load_labels(path: str | Path) -> list[LabeledCase]:
    out = []
    for i, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        d = json.loads(line)
        case = Case(
            id=d["id"], input=d["input"], reference=d.get("reference"), expect=d.get("expect", "answer")
        )
        resp = Response(answer=d["answer"], contexts=[Context(text=t) for t in d.get("contexts", [])])
        if "labels" not in d:
            raise ValueError(f"{path}:{i}: missing labels")
        out.append(LabeledCase(case, resp, d["labels"], d.get("note", "")))
    return out


def cohen_kappa(a: list[bool], b: list[bool]) -> float:
    n = len(a)
    if n == 0:
        return 0.0
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    if pe >= 1.0:
        return 1.0 if po == 1.0 else 0.0
    return (po - pe) / (1 - pe)


def _ranks(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = _ranks(a), _ranks(b)
    if statistics.pstdev(ra) == 0 or statistics.pstdev(rb) == 0:
        return None
    return statistics.correlation(ra, rb)


def _judges(model: str) -> dict[str, LLMJudge]:
    return {
        "faithfulness": FaithfulnessJudge(model),
        "correctness": CorrectnessJudge(model),
        "refusal": RefusalJudge(model),
    }


def _passes(metric: str, s: Score) -> bool:
    return s.value >= PASS_THRESHOLDS[metric]


# ---------------------------------------------------------------- injections


def _wrong_number(answer: str) -> str | None:
    m = re.search(r"\$?\d+(?:\.\d+)?", answer)
    if not m:
        return None
    tok = m.group(0)
    num = tok.lstrip("$")
    new = str(int(float(num)) + 7) if "." not in num else f"{float(num) + 7:.2f}"
    return answer[: m.start()] + ("$" if tok.startswith("$") else "") + new + answer[m.end() :]


def _drop_fact(answer: str, reference: str) -> str:
    sents = sentences(answer)
    if len(sents) <= 1:
        return VAGUE_TEXT
    key = max(sents, key=lambda s: coverage(reference, s))
    return " ".join(s for s in sents if s != key)


def make_injections(cases: list[LabeledCase], n: int = 30) -> list[tuple[str, LabeledCase]]:
    good = [
        lc
        for lc in cases
        if lc.case.expect == "answer"
        and all(lc.labels.get(m, {}).get("pass", True) for m in ("faithfulness", "correctness", "refusal"))
    ]
    kinds = ["wrong_number", "unsupported_claim", "dropped_fact", "false_refusal"]
    out: list[tuple[str, LabeledCase]] = []
    i = 0
    while len(out) < n and i < len(good) * len(kinds):
        lc = good[(i // len(kinds)) % len(good)] if good else None
        kind = kinds[i % len(kinds)]
        i += 1
        if lc is None:
            break
        ans = lc.resp.answer
        if kind == "wrong_number":
            new = _wrong_number(ans)
            if new is None:
                continue
        elif kind == "unsupported_claim":
            new = ans.rstrip() + " " + UNSUPPORTED_CLAIMS[len(out) % len(UNSUPPORTED_CLAIMS)]
        elif kind == "dropped_fact":
            new = _drop_fact(ans, lc.case.reference or "")
        else:
            new = REFUSAL_TEXT
        resp = lc.resp.model_copy(update={"answer": new})
        out.append((kind, LabeledCase(lc.case.model_copy(update={"id": f"{lc.case.id}~{kind}"}), resp, {})))
    return out


async def _detected(kind: str, lc: LabeledCase, judges: dict[str, LLMJudge], k: int) -> bool:
    async def fails(metric: str) -> bool:
        s = await judges[metric].score(lc.case, lc.resp, k=k)
        return s is not None and not _passes(metric, s)

    if kind == "wrong_number":
        return await fails("correctness") or await fails("faithfulness")
    if kind == "unsupported_claim":
        return await fails("faithfulness")
    if kind == "dropped_fact":
        return await fails("correctness")
    return await fails("refusal")


# ---------------------------------------------------------------- main


async def run_calibration(labels_path: str | Path, model: str, *, samples: int = 2) -> CalibrationReport:
    cases = load_labels(labels_path)
    judges = _judges(model)
    k = 1 if model == "offline" else samples
    agreement: dict[str, MetricAgreement] = {}
    for metric, judge in judges.items():
        human_b: list[bool] = []
        judge_b: list[bool] = []
        human_s: list[float] = []
        judge_s: list[float] = []
        consistent = 0
        disagreements = []
        for lc in cases:
            label = lc.labels.get(metric)
            if label is None:
                continue
            s = await judge.score(lc.case, lc.resp, k=k)
            if s is None:
                continue
            h, j = bool(label["pass"]), _passes(metric, s)
            human_b.append(h)
            judge_b.append(j)
            if "score" in label:
                human_s.append(float(label["score"]))
                judge_s.append(s.value)
            if len({_passes(metric, Score(value=x)) for x in s.samples}) <= 1:
                consistent += 1
            if h != j:
                disagreements.append((lc.case.id, h, j, s.reasoning))
        n = len(human_b)
        agreement[metric] = MetricAgreement(
            metric=metric,
            n=n,
            accuracy=sum(a == b for a, b in zip(human_b, judge_b, strict=True)) / n if n else 0.0,
            kappa=cohen_kappa(human_b, judge_b),
            spearman=spearman(human_s, judge_s) if len(human_s) == n else None,
            self_agreement=consistent / n if n else 0.0,
            disagreements=disagreements,
        )
    injection: dict[str, tuple[int, int]] = {}
    for kind, lc in make_injections(cases):
        hit, total = injection.get(kind, (0, 0))
        injection[kind] = (hit + int(await _detected(kind, lc, judges, k)), total + 1)
    report = CalibrationReport(judge=model, agreement=agreement, injection=injection)
    report.markdown = render_report(report, n_cases=len(cases), k=k)
    return report


def target_failures(report: CalibrationReport) -> list[str]:
    """Week-1 bar: κ ≥ 0.6 on faithfulness and correctness, injection detection ≥ 90%."""
    failures: list[str] = []
    for metric in KAPPA_GATED:
        row = report.agreement.get(metric)
        if row is None or row.kappa < TARGETS["kappa"]:
            got = "missing" if row is None else f"{row.kappa:.2f}"
            failures.append(f"{metric} κ {got} < {TARGETS['kappa']}")
    if report.injection_rate < TARGETS["injection"]:
        failures.append(f"injection detection {report.injection_rate:.0%} < {TARGETS['injection']:.0%}")
    return failures


def render_report(r: CalibrationReport, *, n_cases: int, k: int) -> str:
    def status(ok: bool) -> str:
        return "meets target" if ok else "**below target**"

    lines = [
        "# Judge calibration report",
        "",
        f"Judge: `{r.judge}` · samples per case k={k} · labelled cases: {n_cases} · generated {date.today().isoformat()}",
        "",
        "Binarisation: faithfulness passes at ≥ 0.8 of claims supported, correctness at ≥ 4/5, refusal at the right "
        "decline/answer behaviour. κ is Cohen's kappa on those pass/fail labels; Spearman compares the judge score with "
        "the human 1–5 score.",
        "",
        "| Metric | n | Accuracy | Cohen's κ | Spearman | Self-agreement (k) | Target κ ≥ 0.6 |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for m in r.agreement.values():
        rho = "n/a" if m.spearman is None else f"{m.spearman:.2f}"
        target = status(m.kappa >= TARGETS["kappa"]) if m.metric in KAPPA_GATED else "—"
        lines.append(
            f"| {m.metric} | {m.n} | {m.accuracy:.0%} | {m.kappa:.2f} | {rho} | {m.self_agreement:.0%} | {target} |"
        )
    total_hit = sum(h for h, _ in r.injection.values())
    total = sum(t for _, t in r.injection.values())
    lines += [
        "",
        "## Injection test",
        "",
        f"{total} synthetic corruptions of answers labelled good. Detected = the relevant metric flips to fail.",
        "",
        "| Corruption | Detected | Rate |",
        "|---|---:|---:|",
    ]
    for kind, (hit, n) in r.injection.items():
        lines.append(f"| {kind.replace('_', ' ')} | {hit}/{n} | {hit / n:.0%} |")
    lines.append(
        f"| **overall** | {total_hit}/{total} | {r.injection_rate:.0%} ({status(r.injection_rate >= TARGETS['injection'])}, target ≥ 90%) |"
    )
    dis = [(m.metric, d) for m in r.agreement.values() for d in m.disagreements]
    if dis:
        lines += ["", "## Disagreements with human labels", ""]
        for metric, (cid, h, j, why) in dis[:15]:
            lines.append(
                f"- `{cid}` {metric}: human {'pass' if h else 'fail'}, judge {'pass' if j else 'fail'} — {why[:160]}"
            )
    if r.judge == "offline":
        lines += [
            "",
            "> These numbers are for the offline heuristic judge (no LLM key in this environment). Self-agreement is "
            "trivially 100% because it is deterministic. Re-run `evalbot calibrate --judge default` with an API key to "
            "calibrate the LLM judge before freezing prompts v1.",
        ]
    return "\n".join(lines) + "\n"
