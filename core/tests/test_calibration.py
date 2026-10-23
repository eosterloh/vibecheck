from __future__ import annotations

import json
from pathlib import Path

import pytest

from evalcore.calibration import (
    _wrong_number,
    cohen_kappa,
    load_labels,
    make_injections,
    run_calibration,
    spearman,
    target_failures,
)

LABELS = Path(__file__).resolve().parents[1] / "calibration" / "labels.jsonl"


def test_kappa() -> None:
    assert cohen_kappa([True, False, True, False], [True, False, True, False]) == 1.0
    assert cohen_kappa([True, True, False, False], [True, False, True, False]) == 0.0
    assert cohen_kappa([True] * 4, [True] * 4) == 1.0
    assert cohen_kappa([True, True, True, False], [True, True, False, False]) == pytest.approx(0.5)


def test_spearman() -> None:
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert spearman([1, 1, 1], [1, 2, 3]) is None


def test_wrong_number() -> None:
    assert _wrong_number("Refunds within 30 days.") == "Refunds within 37 days."
    assert _wrong_number("Growth costs $79/month.") == "Growth costs $86/month."
    assert _wrong_number("No digits here.") is None


def test_labels_file_shape() -> None:
    cases = load_labels(LABELS)
    assert len(cases) == 40
    ids = [c.case.id for c in cases]
    assert len(set(ids)) == 40
    for lc in cases:
        assert set(lc.labels) <= {"faithfulness", "correctness", "refusal"}
        for lab in lc.labels.values():
            assert isinstance(lab["pass"], bool)
            if "score" in lab:
                assert 1 <= lab["score"] <= 5
    injections = make_injections(cases)
    assert len(injections) == 30
    assert {k for k, _ in injections} == {
        "wrong_number",
        "unsupported_claim",
        "dropped_fact",
        "false_refusal",
    }


async def test_offline_calibration_runs(tmp_path: Path) -> None:
    report = await run_calibration(LABELS, "offline")
    assert set(report.agreement) == {"faithfulness", "correctness", "refusal"}
    assert sum(t for _, t in report.injection.values()) == 30
    assert "# Judge calibration report" in report.markdown
    for m in report.agreement.values():
        assert 0.0 <= m.accuracy <= 1.0
    assert target_failures(report) == []


def test_load_labels_rejects_missing_labels(tmp_path: Path) -> None:
    p = tmp_path / "l.jsonl"
    p.write_text(json.dumps({"id": "x", "input": "q", "answer": "a"}) + "\n")
    with pytest.raises(ValueError, match="missing labels"):
        load_labels(p)
