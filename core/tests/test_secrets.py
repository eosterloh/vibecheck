"""Secrets stay out of suite.yaml and out of stored run JSON."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalcore.cli import app
from evalcore.models import Response
from evalcore.suite_io import (
    literal_secret_findings,
    validate_file,
    write_json,
)

from helpers import make_run, make_suite

runner = CliRunner()


def test_literal_secret_findings_ignore_placeholders() -> None:
    assert literal_secret_findings({"Authorization": "Bearer ${APP_TOKEN}"}) == []
    found = literal_secret_findings({"Authorization": "Bearer sk-live-secret-value"})
    assert found and "Authorization" in found[0]
    assert "sk-live-secret-value" not in found[0]
    assert literal_secret_findings({"X-Api-Key": "not-a-short-token"})


def test_validate_flags_literal_secrets(tmp_path: Path) -> None:
    suite = make_suite()
    assert suite.target.kind == "http"
    suite = suite.model_copy(
        update={
            "target": suite.target.model_copy(
                update={"headers": {"Authorization": "Bearer sk-live-secret-value"}}
            )
        }
    )
    path = tmp_path / "suite.yaml"
    path.write_text("name: x\n")  # replaced below
    from evalcore.suite_io import save_suite

    save_suite(suite, path)
    loaded, warnings = validate_file(path)
    assert loaded is not None
    assert any("literal secret" in warning for warning in warnings)
    res = runner.invoke(app, ["validate", str(path)])
    assert res.exit_code == 3
    assert "literal secret" in res.output


def test_init_refuses_to_write_literal_secret_headers(tmp_path: Path) -> None:
    out = tmp_path / "suite.yaml"
    res = runner.invoke(
        app,
        [
            "init",
            "--docs",
            "demos/rag_app/docs",
            "--seeds",
            "demos/seeds.txt",
            "--no-probe",
            "--out",
            str(out),
            "--header",
            "Authorization: Bearer sk-live-secret-value",
        ],
    )
    assert res.exit_code == 3
    assert "literal secret" in res.output
    assert not out.exists()


def test_init_declares_env_and_pins_the_host(tmp_path: Path) -> None:
    out = tmp_path / "suite.yaml"
    res = runner.invoke(
        app,
        [
            "init",
            "--docs",
            "demos/rag_app/docs",
            "--seeds",
            "demos/seeds.txt",
            "--no-probe",
            "--url",
            "http://127.0.0.1:8851/ask",
            "--header",
            "Authorization: Bearer ${APP_TOKEN}",
            "--out",
            str(out),
        ],
    )
    assert res.exit_code == 0, res.output
    from evalcore.suite_io import load_suite

    suite = load_suite(out)
    assert suite.target.kind == "http"
    assert suite.target.allowed_env == ["APP_TOKEN"]
    assert suite.target.allowed_hosts == ["127.0.0.1"]
    assert "sk-" not in out.read_text()


def test_stored_run_redacts_secrets_and_sensitive_bodies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-live-secret-value")
    run = make_run({"faithfulness": {"c0": 1.0}})
    leaked = run.cases[0].model_copy(
        update={
            "response": Response(
                answer="the key is sk-live-secret-value",
                raw={
                    "answer": "ok",
                    "api_key": "sk-live-secret-value",
                    "note": "Bearer sk-live-secret-value",
                },
                error="HTTP 401: Bearer sk-live-secret-value",
            )
        }
    )
    run = run.model_copy(update={"cases": [leaked]})
    path = write_json(run, tmp_path / "run.json")
    text = path.read_text()
    assert "sk-live-secret-value" not in text
    assert "[redacted]" in text
    loaded = text
    assert "api_key" in loaded
