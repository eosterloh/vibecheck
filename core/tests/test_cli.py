from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalcore.cli import app
from evalcore.models import Baseline
from evalcore.suite_io import load_suite, save_suite, write_json

from helpers import make_run, make_suite

runner = CliRunner()
IDS = [f"c{i:02d}" for i in range(30)]


def _write_runs(tmp: Path, pr_value: float, pr_latency: float = 50.0) -> tuple[Path, Path]:
    base = [
        make_run(
            {"faithfulness": {c: 0.95 for c in IDS}, "correctness": {c: 0.8 for c in IDS}},
            latency={c: 50.0 for c in IDS},
        )
        for _ in range(3)
    ]
    b = Baseline(suite_name="test-suite", suite_hash="h1", runs=base)
    bp = write_json(b, tmp / "baseline.json")
    pr = make_run(
        {"faithfulness": {c: pr_value for c in IDS}, "correctness": {c: 0.8 for c in IDS}},
        latency={c: pr_latency for c in IDS},
    )
    rp = write_json(pr, tmp / "pr.json")
    return bp, rp


@pytest.fixture
def suite_file(tmp_path: Path) -> Path:
    s = make_suite(metrics=["faithfulness", "correctness", "latency"])
    return save_suite(s, tmp_path / "suite.yaml")


def test_validate_and_schema(suite_file: Path, tmp_path: Path) -> None:
    res = runner.invoke(app, ["validate", str(suite_file), "--schema-out", str(tmp_path / "schema.json")])
    assert res.exit_code == 0, res.output
    assert "valid" in res.output
    assert json.loads((tmp_path / "schema.json").read_text())["title"].startswith("evalcore")
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\n")
    assert runner.invoke(app, ["validate", str(bad)]).exit_code == 3


@pytest.mark.parametrize(
    ("pr_value", "pr_latency", "fail_on", "code"),
    [
        (0.95, 50.0, "fail", 0),
        (0.70, 50.0, "fail", 1),
        (0.95, 700.0, "fail", 0),
        (0.95, 700.0, "warn", 2),
    ],
)
def test_compare_exit_codes(
    tmp_path: Path, suite_file: Path, pr_value: float, pr_latency: float, fail_on: str, code: int
) -> None:
    bp, rp = _write_runs(tmp_path, pr_value, pr_latency)
    out = tmp_path / "card.md"
    res = runner.invoke(
        app,
        [
            "compare",
            "--baseline",
            str(bp),
            "--run",
            str(rp),
            "--suite",
            str(suite_file),
            "--fail-on",
            fail_on,
            "--format",
            "md",
            "--out",
            str(out),
        ],
    )
    assert res.exit_code == code, res.output
    assert out.read_text().startswith("## evalbot:")


def test_compare_json_out(tmp_path: Path, suite_file: Path) -> None:
    bp, rp = _write_runs(tmp_path, 0.7)
    out = tmp_path / "gate.json"
    res = runner.invoke(
        app,
        ["compare", "--baseline", str(bp), "--run", str(rp), "--suite", str(suite_file), "--out", str(out)],
    )
    assert res.exit_code == 1
    data = json.loads(out.read_text())
    assert data["verdict"] == "fail"
    assert {m["metric"] for m in data["metrics"]} == {"faithfulness", "correctness", "latency"}


def test_compare_hash_mismatch_exits_infra(tmp_path: Path, suite_file: Path) -> None:
    bp, _rp = _write_runs(tmp_path, 0.95)
    other = make_run(
        {"faithfulness": {c: 0.95 for c in IDS}, "correctness": {c: 0.8 for c in IDS}},
        suite_hash="different",
    )
    rp = write_json(other, tmp_path / "other.json")
    out = tmp_path / "card.md"
    res = runner.invoke(
        app,
        [
            "compare",
            "--baseline",
            str(bp),
            "--run",
            str(rp),
            "--suite",
            str(suite_file),
            "--format",
            "md",
            "--out",
            str(out),
        ],
    )
    assert res.exit_code == 3, res.output
    text = out.read_text()
    assert "Infra error" in text
    assert "suite changed" in text


def test_missing_files_are_infra_errors(tmp_path: Path) -> None:
    res = runner.invoke(
        app, ["compare", "--baseline", str(tmp_path / "nope.json"), "--run", str(tmp_path / "x.json")]
    )
    assert res.exit_code == 3
    res = runner.invoke(app, ["run", "--suite", str(tmp_path / "missing.yaml")])
    assert res.exit_code == 3


def test_accept_rolls_window(tmp_path: Path, suite_file: Path) -> None:
    bp, rp = _write_runs(tmp_path, 0.9)
    res = runner.invoke(app, ["accept", "--run", str(rp), "--baseline", str(bp), "--suite", str(suite_file)])
    assert res.exit_code == 0, res.output
    b = Baseline.model_validate_json(bp.read_text())
    assert len(b.runs) == 3 and b.runs[-1].cases[0].scores["faithfulness"].value == 0.9
    other = make_run({"faithfulness": {c: 0.9 for c in IDS}}, suite_hash="different")
    op = write_json(other, tmp_path / "other.json")
    res = runner.invoke(app, ["accept", "--run", str(op), "--baseline", str(bp), "--suite", str(suite_file)])
    assert res.exit_code == 3 and "frozen per suite" in res.output.replace("\n", " ")


@pytest.mark.parametrize("contexts", [True, False])
def test_init_gates_context_recall_only_with_contexts(tmp_path: Path, contexts: bool) -> None:
    out = tmp_path / "suite.yaml"
    args = [
        "init",
        "--docs",
        "demos/rag_app/docs",
        "--seeds",
        "demos/seeds.txt",
        "--no-probe",
        "--out",
        str(out),
    ]
    if contexts:
        args += ["--contexts-path", "$.sources[*].text"]
    res = runner.invoke(app, args)
    assert res.exit_code == 0, res.output
    suite = load_suite(out)
    assert ("context_recall" in suite.gate.gated) is contexts
    assert ("faithfulness" in suite.metrics) is contexts


def test_cli_version_flag() -> None:
    res = runner.invoke(app, ["--version"])
    assert res.exit_code == 0, res.output
    assert "evalbot" in res.output
