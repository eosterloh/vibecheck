from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from evalcore.importers.formula import is_simple
from evalcore.importers.openai import (
    OpenAIAPIError,
    OpenAIClient,
    fetch_bundle,
    import_bundle,
    import_file,
    import_live,
    write_outputs,
)
from evalcore.suite_io import dump_yaml, suite_to_dict

FROZEN = date(2026, 10, 13)
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "openai"
GOLDEN = Path(__file__).resolve().parent / "golden" / "openai"
FIXTURE_NAMES = [
    "string_check",
    "text_similarity",
    "label_model",
    "score_model",
    "python",
    "multi",
    "unknown",
    "support_bot_full",
]
SECRET = "sk-test-secret-do-not-leak"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_golden_suite_and_report(name: str) -> None:
    result = import_bundle(_load(name), today=FROZEN)
    yaml_path = GOLDEN / f"{name}.yaml"
    report_path = GOLDEN / f"{name}.md"
    got_yaml = dump_yaml(suite_to_dict(result.suite))
    got_md = result.report_md
    if os.environ.get("UPDATE_GOLDEN") == "1":
        yaml_path.parent.mkdir(parents=True, exist_ok=True)
        yaml_path.write_text(got_yaml)
        report_path.write_text(got_md)
    assert yaml_path.read_text() == got_yaml
    assert report_path.read_text() == got_md
    assert "Nothing was silently dropped." in result.report_md


def test_unknown_grader_is_preserved() -> None:
    result = import_bundle(_load("unknown"), today=FROZEN)
    raw = result.suite.x_openai["unmapped"]
    assert raw[0]["type"] == "pairwise"
    assert raw[0]["name"] == "human_pref"
    assert result.unmapped == [("human_pref", "unsupported grader type 'pairwise'")]
    assert "human_pref" in result.report_md
    assert "pairwise" in result.report_md
    assert result.mapped == []
    assert result.suite.graders == []


def test_python_requires_opt_in() -> None:
    blocked = import_bundle(_load("python"), today=FROZEN)
    assert blocked.unmapped[0][0] == "mentions_sku"
    assert "requires --allow-python" in blocked.unmapped[0][1]
    assert blocked.suite.cases[0].assert_ == []
    assert blocked.suite.x_openai["unmapped"][0]["source"].startswith("def grade")
    assert "sandboxed, no network" in blocked.report_md

    allowed = import_bundle(_load("python"), allow_python=True, today=FROZEN)
    assertion = allowed.suite.cases[0].assert_[0]
    assert assertion.type == "python"
    assert assertion.source == blocked.suite.x_openai["unmapped"][0]["source"]
    assert assertion.threshold == 1
    assert allowed.unmapped == []
    assert allowed.suite.x_openai["preserved"]["python_image_tags"]["mentions_sku"] == "2025-05-08"
    assert "mentions_sku" in allowed.mapped


def test_multi_formula_is_renamed_and_simple() -> None:
    result = import_bundle(_load("multi"), today=FROZEN)
    multi = next(grader for grader in result.suite.graders if grader.type == "multi")
    assert multi.name == "field_match"
    assert multi.inputs == ["field_match__name", "field_match__email"]
    assert multi.calculate_output == "(field_match__name + field_match__email) / 2"
    assert is_simple(multi.calculate_output or "", multi.inputs)
    assert "field_match" in result.suite.metrics
    name_assert = result.suite.cases[0].assert_[0]
    email_assert = result.suite.cases[0].assert_[1]
    assert name_assert.name == "field_match__name"
    assert name_assert.type == "similarity"
    assert email_assert.name == "field_match__email"
    assert email_assert.type == "equals"
    assert email_assert.value == "ada@analytical.example"
    assert any(name == "field_match.name" and "output_json" in reason for name, reason in result.approximated)


def test_complex_formula_is_unmapped_without_dropping_subs() -> None:
    bundle = {
        "eval": {
            "id": "eval_complex",
            "object": "eval",
            "name": "Complex formula",
            "data_source_config": {"type": "custom", "item_schema": {"type": "object"}},
            "testing_criteria": [
                {
                    "type": "multi",
                    "name": "combo",
                    "calculate_output": "sqrt(name) + email ** 2",
                    "graders": {
                        "name": {
                            "type": "string_check",
                            "name": "name_eq",
                            "input": "{{ sample.output_text }}",
                            "operation": "eq",
                            "reference": "{{ item.name }}",
                        },
                        "email": {
                            "type": "string_check",
                            "name": "email_eq",
                            "input": "{{ sample.output_text }}",
                            "operation": "eq",
                            "reference": "{{ item.email }}",
                        },
                    },
                }
            ],
        },
        "items": [{"id": "c1", "name": "Ada", "email": "ada@example.com"}],
    }
    result = import_bundle(bundle, today=FROZEN)
    assert result.suite.graders == []
    assert [row[0] for row in result.unmapped] == ["combo"]
    assert result.unmapped[0][1].startswith("formula too complex:")
    assert {item.name for item in result.suite.cases[0].assert_} == {"combo__name", "combo__email"}
    assert result.suite.x_openai["unmapped"][0]["type"] == "multi"
    assert "Nothing was silently dropped." in result.report_md


def test_recorded_outputs_follow_latest_completed_run() -> None:
    item = {"id": "q1", "question": "Hi", "ideal": "Hello"}
    newer_ok = _run("new-ok", 20, "completed", "fresh reply", item, model="gpt-4.1-mini")
    older = _run("old", 10, "completed", "old reply", item, model="gpt-4o-mini")
    newer_failed = _run("new-failed", 30, "failed", "should-not-use", item, model="gpt-4o")
    bundle = {
        "eval": {
            "id": "eval_runs",
            "object": "eval",
            "name": "Recorded",
            "data_source_config": {"type": "logs"},
            "testing_criteria": [
                {
                    "type": "string_check",
                    "name": "exact",
                    "input": "{{ sample.output_text }}",
                    "operation": "eq",
                    "reference": "{{ item.ideal }}",
                }
            ],
        },
        "runs": [newer_ok, older, newer_failed],
    }
    result = import_bundle(bundle, today=FROZEN)
    recorded = result.suite.cases[0].meta["x-openai"]
    assert recorded["recorded_output"] == "fresh reply"
    assert recorded["recorded_results"]["exact"] == {"score": 1, "passed": True}
    assert result.suite.target.model == "gpt-4o"

    skipped = import_bundle(bundle, include_runs=False, today=FROZEN)
    assert "x-openai" not in skipped.suite.cases[0].meta
    assert "include_runs is false" in skipped.report_md


def test_output_matches_item_equality_without_id() -> None:
    item = {"question": "Hi", "ideal": "Hello"}
    run = _run("only", 1, "completed", "Hello", {**item, "extra": True})
    run["output_items"][0]["datasource_item_id"] = 99
    run["output_items"][0]["datasource_item"] = dict(item)
    bundle = {
        "eval": {
            "id": "eval_eq",
            "object": "eval",
            "name": "Equality match",
            "data_source_config": {"type": "custom", "item_schema": {"type": "object"}},
            "testing_criteria": [],
        },
        "items": [item],
        "runs": [run],
    }
    result = import_bundle(bundle, today=FROZEN)
    assert result.suite.cases[0].meta["x-openai"]["recorded_output"] == "Hello"


def test_item_reference_and_placeholder_targets() -> None:
    bare = {
        "id": "eval_bare",
        "object": "eval",
        "name": "Bare eval",
        "data_source_config": {"type": "stored_completions", "metadata": {"usecase": "chat"}},
        "testing_criteria": [],
    }
    placeholder = import_bundle(bare, today=FROZEN)
    assert placeholder.suite.target.kind == "model_prompt"
    assert placeholder.suite.target.model == "gpt-4o-mini"
    assert placeholder.suite.target.input_messages[0].content == "{{ input }}"
    assert "placeholder to edit" in placeholder.report_md
    assert "kind: http" in placeholder.report_md
    assert placeholder.suite.cases == []

    referenced = import_bundle(
        {
            "eval": bare,
            "items": [{"id": "q1", "question": "Capital of France?"}],
            "runs": [
                {
                    "id": "run_ref",
                    "name": "responses run",
                    "status": "completed",
                    "created_at": 5,
                    "model": "gpt-4o-mini",
                    "data_source": {
                        "type": "responses",
                        "model": "gpt-4.1-mini",
                        "input_messages": {"type": "item_reference", "item_reference": "item.question"},
                        "sampling_params": {"temperature": 0, "max_completion_tokens": 32, "seed": 3},
                    },
                }
            ],
        },
        today=FROZEN,
    )
    message = referenced.suite.target.input_messages[0]
    assert message.role == "user"
    assert message.content == "{{ item.question }}"
    assert referenced.suite.cases[0].input == "Capital of France?"
    assert referenced.suite.target.model == "gpt-4.1-mini"
    assert referenced.suite.target.max_tokens == 32
    assert referenced.suite.target.seed == 3


def test_input_key_priority_and_developer_role() -> None:
    result = import_bundle(_load("label_model"), today=FROZEN)
    grader = result.suite.graders[0]
    assert grader.input[0].role == "developer"
    assert (
        grader.input[0].content
        == "Classify the statement as positive, neutral, or negative. Reply with one label."
    )
    assert "{{ sample.output_text }}" in grader.input[1].content
    assert "{{ item.text }}" in grader.input[1].content
    assert result.suite.cases[0].input == "The jacket arrived early and fits well."
    assert result.suite.cases[0].reference == "positive"
    assert result.suite.metrics == ["sentiment"]

    both = import_bundle(
        {
            "eval": {
                "id": "eval_keys",
                "object": "eval",
                "name": "Key priority",
                "data_source_config": {"type": "custom", "item_schema": {"type": "object"}},
                "testing_criteria": [],
            },
            "items": [
                {
                    "input": "from-input",
                    "question": "from-question",
                    "ideal": "from-ideal",
                    "answer": "from-answer",
                }
            ],
        },
        today=FROZEN,
    )
    assert both.suite.cases[0].input == "from-input"
    assert both.suite.cases[0].reference == "from-ideal"


def test_similarity_metric_fallbacks_and_neq() -> None:
    bundle = {
        "eval": {
            "id": "eval_metrics",
            "object": "eval",
            "name": "Metric fallbacks",
            "data_source_config": {"type": "custom", "item_schema": {"type": "object"}},
            "testing_criteria": [
                {
                    "type": "text_similarity",
                    "name": "meteor_score",
                    "input": "{{ sample.output_text }}",
                    "reference": "{{ item.ideal }}",
                    "evaluation_metric": "meteor",
                    "pass_threshold": 0.2,
                },
                {
                    "type": "text_similarity",
                    "name": "rouge5",
                    "input": "{{sample.output_text}}",
                    "reference": "literal",
                    "evaluation_metric": "rouge_5",
                    "pass_threshold": 0.1,
                },
                {
                    "type": "string_check",
                    "name": "differs",
                    "input": "{{ sample.output_text }}",
                    "operation": "neq",
                    "reference": "nope",
                },
            ],
        },
        "items": [{"id": "1", "ideal": "yes"}],
    }
    result = import_bundle(bundle, today=FROZEN)
    meteor, rouge, differs = result.suite.cases[0].assert_
    assert meteor.metric == "bleu"
    assert rouge.metric == "rouge_l"
    assert rouge.value == "literal"
    assert differs.type == "not_equals"
    assert any("meteor" in reason for _, reason in result.approximated)
    assert any("rouge_5" in reason for _, reason in result.approximated)
    assert "differs" in result.mapped


def test_support_bot_uses_newest_template_and_recordings() -> None:
    result = import_bundle(_load("support_bot_full"), today=FROZEN)
    target = result.suite.target
    assert target.model == "gpt-4o"
    assert target.input_messages[0].role == "developer"
    assert "Northwind Outfitters" in target.input_messages[0].content
    assert target.input_messages[1].content == "{{ item.question }}"
    assert target.temperature == 0
    assert target.max_tokens == 300
    assert target.seed == 7
    assert len(result.suite.cases) == 8
    first = result.suite.cases[0]
    assert first.id == "ticket-001"
    assert first.input == "How long do I have to return an item?"
    assert first.reference == "You can return unworn items within 30 days of delivery."
    assert first.tags == ["openai"]
    assert first.origin == "imported"
    assert first.meta["x-openai"]["recorded_output"].startswith("You can return")
    assert (
        result.suite.cases[6].meta["x-openai"]["recorded_output"] == "I am not sure, please try again later."
    )
    assert result.suite.metrics == ["assertions", "tone", "completeness", "policy_and_tone"]
    assert result.suite.gate.gated == result.suite.metrics
    assert result.suite.meta["imported"] == "2026-10-13"
    assert result.suite.x_openai["preserved"]["file_ids"][0]["file_id"] == "file_support_items"
    assert "gpt-4o candidate" in result.report_md
    assert "6/8" in result.report_md
    assert SECRET not in result.report_md


def test_import_file_list_and_write_outputs(tmp_path: Path) -> None:
    listed = tmp_path / "all.json"
    listed.write_text(json.dumps([_load("unknown"), _load("python")]))
    results = import_file(listed, today=FROZEN)
    assert [item.suite.name for item in results] == ["human-preference", "sku-mentions"]

    suite_path, report_path = write_outputs(results[0], tmp_path / "out" / "suite.yaml")
    assert suite_path.name == "suite.yaml"
    assert report_path.name == "MIGRATION_REPORT.md"
    assert report_path.read_text() == results[0].report_md
    assert suite_path.read_text().startswith("# Generated by evalbot.")


@pytest.mark.asyncio
async def test_client_paginates_evals_and_output_items() -> None:
    eval_pages: list[str] = []
    item_pages: list[str] = []

    def _evals(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {SECRET}"
        after = request.url.params.get("after") or ""
        eval_pages.append(after)
        if not after:
            body = {
                "object": "list",
                "data": [{"id": "eval_a", "object": "eval", "name": "A"}],
                "has_more": True,
                "last_id": "eval_a",
            }
        else:
            assert after == "eval_a"
            body = {
                "object": "list",
                "data": [{"id": "eval_b", "object": "eval", "name": "B"}],
                "has_more": False,
                "last_id": "eval_b",
            }
        return httpx.Response(200, json=body)

    def _items(request: httpx.Request) -> httpx.Response:
        after = request.url.params.get("after") or ""
        item_pages.append(after)
        if not after:
            body = {
                "object": "list",
                "data": [{"id": "out_1", "datasource_item": {"id": "q1"}, "results": []}],
                "has_more": True,
                "last_id": "out_1",
            }
        else:
            assert after == "out_1"
            body = {
                "object": "list",
                "data": [{"id": "out_2", "datasource_item": {"id": "q2"}, "results": []}],
                "has_more": False,
                "last_id": "out_2",
            }
        return httpx.Response(200, json=body)

    with respx.mock(base_url="https://api.openai.com/v1", assert_all_called=False) as router:
        router.get("/evals").mock(side_effect=_evals)
        router.get("/evals/eval_a/runs/run_1/output_items").mock(side_effect=_items)
        async with httpx.AsyncClient(base_url="https://api.openai.com/v1") as http:
            client = OpenAIClient(SECRET, http=http)
            found = await client.list_evals()
            items = await client.list_output_items("eval_a", "run_1")
            await client.aclose()
    assert [ev["id"] for ev in found] == ["eval_a", "eval_b"]
    assert [item["id"] for item in items] == ["out_1", "out_2"]
    assert eval_pages == ["", "eval_a"]
    assert item_pages == ["", "out_1"]


@pytest.mark.asyncio
async def test_api_key_never_appears_in_report_suite_or_errors() -> None:
    eval_body = {
        "id": "eval_live",
        "object": "eval",
        "name": "Live sample",
        "created_at": 1750000000,
        "data_source_config": {
            "type": "custom",
            "item_schema": {"type": "object"},
            "include_sample_schema": True,
        },
        "testing_criteria": [
            {
                "type": "string_check",
                "name": "exact",
                "input": "{{ sample.output_text }}",
                "operation": "eq",
                "reference": "{{ item.ideal }}",
            }
        ],
    }
    run_body = {
        "object": "list",
        "has_more": False,
        "last_id": "run_1",
        "data": [
            {
                "id": "run_1",
                "name": "run",
                "status": "completed",
                "model": "gpt-4o-mini",
                "created_at": 10,
                "result_counts": {"total": 1, "passed": 1, "failed": 0, "errored": 0},
                "per_testing_criteria_results": [{"testing_criteria": "exact", "passed": 1, "failed": 0}],
                "data_source": {
                    "type": "completions",
                    "model": "gpt-4o-mini",
                    "input_messages": {
                        "type": "template",
                        "template": [{"role": "user", "content": "{{ item.question }}"}],
                    },
                    "source": {
                        "type": "file_content",
                        "content": [{"item": {"id": "q1", "question": "Ping?", "ideal": "Pong"}}],
                    },
                },
            }
        ],
    }
    items_body = {
        "object": "list",
        "has_more": False,
        "last_id": "out_1",
        "data": [
            {
                "id": "out_1",
                "datasource_item_id": "q1",
                "datasource_item": {"id": "q1", "question": "Ping?", "ideal": "Pong"},
                "results": [{"name": "exact", "score": 1, "passed": True}],
                "sample": {"output": [{"role": "assistant", "content": "Pong"}]},
            }
        ],
    }
    with respx.mock(base_url="https://api.openai.com/v1", assert_all_called=False) as router:
        router.get("/evals").mock(
            return_value=httpx.Response(
                200, json={"object": "list", "data": [eval_body], "has_more": False, "last_id": "eval_live"}
            )
        )
        router.get("/evals/eval_live").mock(return_value=httpx.Response(200, json=eval_body))
        router.get("/evals/eval_live/runs").mock(return_value=httpx.Response(200, json=run_body))
        router.get("/evals/eval_live/runs/run_1/output_items").mock(
            return_value=httpx.Response(200, json=items_body)
        )
        router.get("/evals/missing").mock(
            return_value=httpx.Response(401, text=json.dumps({"error": {"message": f"invalid key {SECRET}"}}))
        )
        results = await import_live(SECRET, all_evals=True, today=FROZEN)
        async with httpx.AsyncClient(base_url="https://api.openai.com/v1") as http:
            client = OpenAIClient(SECRET, http=http)
            with pytest.raises(OpenAIAPIError) as caught:
                await client.get_eval("missing")
            await client.aclose()
        bare = OpenAIClient(SECRET)
        try:
            skipped = await fetch_bundle(bare, "eval_live", include_runs=False)
        finally:
            await bare.aclose()
    blob = results[0].report_md + results[0].suite.model_dump_json()
    assert SECRET not in blob
    assert SECRET not in str(caught.value)
    assert "[redacted]" in str(caught.value)
    assert "runs" not in skipped
    assert results[0].suite.cases[0].meta["x-openai"]["recorded_output"] == "Pong"
    assert repr(OpenAIClient(SECRET)) == "OpenAIClient(base_url=...)"


def test_demo_openai_export_sample_cli_end_to_end(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from evalcore.cli import app

    repo_root = Path(__file__).resolve().parents[2]
    sample = repo_root / "demos" / "openai_export_sample.json"
    assert sample.exists()

    runner = CliRunner()
    suite_out = tmp_path / "suite.yaml"
    res = runner.invoke(
        app,
        ["import-openai", "--from-file", str(sample), "--allow-python", "--out", str(suite_out)],
    )
    assert res.exit_code == 0, res.output
    assert suite_out.exists()
    report_out = tmp_path / "MIGRATION_REPORT.md"
    assert report_out.exists()
    report = report_out.read_text()
    assert "Parcelpath Support Assistant" in report
    assert "Nothing was silently dropped." in report

    val = runner.invoke(app, ["validate", str(suite_out)])
    assert val.exit_code == 0, val.output

    run_out = tmp_path / "run.json"
    ran = runner.invoke(
        app,
        [
            "run",
            "--suite",
            str(suite_out),
            "--judge",
            "offline",
            "--allow-python",
            "--no-cache",
            "--out",
            str(run_out),
        ],
    )
    assert ran.exit_code == 0, ran.output
    data = json.loads(run_out.read_text())
    assert len(data["cases"]) == 6
    assert data["cases"][0]["scores"]["assertions"]["value"] == 1.0
    assert data["cases"][5]["scores"]["assertions"]["value"] < 1.0


def _run(name: str, created_at: int, status: str, output: str, item: dict, model: str = "gpt-4o") -> dict:
    return {
        "id": f"run_{name}",
        "name": name,
        "status": status,
        "model": model,
        "created_at": created_at,
        "result_counts": {"total": 1, "passed": 1 if status == "completed" else 0, "failed": 0, "errored": 0},
        "per_testing_criteria_results": [{"testing_criteria": "exact", "passed": 1, "failed": 0}],
        "data_source": {
            "type": "completions",
            "model": model,
            "input_messages": {
                "type": "template",
                "template": [
                    {"role": "developer", "content": "Be brief."},
                    {"role": "user", "content": "{{ item.question }}"},
                ],
            },
            "sampling_params": {"temperature": 0, "max_completion_tokens": 16},
            "source": {"type": "file_content", "content": [{"item": item}]},
        },
        "output_items": [
            {
                "datasource_item_id": item.get("id"),
                "datasource_item": item,
                "results": [{"name": "exact", "score": 1, "passed": True}],
                "sample": {"output": [{"role": "assistant", "content": output}]},
            }
        ],
    }
