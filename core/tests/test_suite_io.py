from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from evalcore.models import Assertion, Case, Message, ModelPromptTarget, Suite
from evalcore.suite_io import (
    MissingEnvError,
    SuiteError,
    interpolate_env,
    load_suite,
    save_suite,
    suite_hash,
    suite_json_schema,
    validate_file,
)

from helpers import make_suite

PLAN_EXAMPLE = """
version: 1
name: docs-assistant
target:
  kind: http
  url: ${EVAL_TARGET_URL}
  headers: { Authorization: "Bearer ${APP_TOKEN}" }
  body_template: '{"question": "{{input}}"}'
  answer_path: $.answer
  contexts_path: $.sources[*].text
metrics: [faithfulness, correctness, refusal, context_recall, latency]
gate: { min_effect: 0.03, gated: [faithfulness, correctness, refusal], baseline_runs: 3 }
judge: { model: default, samples: 2, prompts: v1 }
cases:
  - id: refund-window-annual
    input: "What's the refund window for annual plans?"
    reference: "30 days from purchase."
    sources: ["docs/billing.md#L10-L14"]
    origin: generated
  - id: oos-weather
    input: "What's the weather in Denver?"
    expect: refuse
    origin: out_of_scope
  - id: status-json
    input: "Return order 123 status as JSON"
    assert: [{ type: json_schema, schema: { required: [status] } }]
meta: { generator: ragas@pinned, gen_model: default, seed: 7, created: 2026-10-16 }
"""


def test_plan_example_parses(tmp_path: Path) -> None:
    p = tmp_path / "suite.yaml"
    p.write_text(PLAN_EXAMPLE)
    s = load_suite(p)
    assert s.name == "docs-assistant"
    assert s.cases[1].expect == "refuse"
    assert s.cases[2].assert_[0].schema_ == {"required": ["status"]}
    assert "assertions" in s.effective_metrics()


def test_roundtrip_keeps_env_placeholders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_TOKEN", "super-secret")
    p = tmp_path / "suite.yaml"
    p.write_text(PLAN_EXAMPLE)
    s = load_suite(p)
    out = save_suite(s, tmp_path / "out.yaml")
    text = out.read_text()
    assert "super-secret" not in text
    assert "${APP_TOKEN}" in text
    again = load_suite(out)
    assert again.model_dump(mode="json") == s.model_dump(mode="json")


def test_interpolate_env() -> None:
    env = {"A": "1"}
    assert interpolate_env("x${A}y", env) == "x1y"
    assert interpolate_env("${B:-dflt}", env) == "dflt"
    with pytest.raises(MissingEnvError, match="B"):
        interpolate_env("${B}", env)


def test_duplicate_ids_and_unknown_metrics_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        make_suite([Case(id="a", input="q"), Case(id="a", input="q2")])
    with pytest.raises(ValueError, match="unknown metrics"):
        make_suite(metrics=["faithfulness", "vibes"])


def test_invalid_file_reports_field(tmp_path: Path) -> None:
    p = tmp_path / "bad.yaml"
    p.write_text("name: x\ntarget: {kind: http}\ncases: []\n")
    with pytest.raises(SuiteError, match=r"target\.http\.url"):
        load_suite(p)
    suite, problems = validate_file(p)
    assert suite is None and problems


def test_validate_warnings(tmp_path: Path) -> None:
    s = make_suite()
    p = save_suite(s, tmp_path / "s.yaml")
    suite, warnings = validate_file(p)
    assert suite is not None
    assert any("only 2 cases" in w for w in warnings)
    assert any("EVAL_TARGET_URL" in w for w in warnings)


def test_suite_hash_ignores_target_url() -> None:
    a = make_suite()
    b = a.model_copy(update={"target": a.target.model_copy(update={"url": "http://preview-123"})})
    assert suite_hash(a) == suite_hash(b)
    c = make_suite([Case(id="refund", input="changed?")])
    assert suite_hash(a) != suite_hash(c)


def test_json_schema_export() -> None:
    schema = suite_json_schema()
    assert schema["title"].startswith("evalcore suite")
    assert "cases" in schema["properties"]
    assert "x-openai" in schema["properties"]


def test_model_prompt_suite_and_graders_roundtrip(tmp_path: Path) -> None:
    s = Suite(
        name="imported",
        target=ModelPromptTarget(
            model="gpt-4o-mini", input_messages=[Message(role="user", content="{{ item.q }}")]
        ),
        metrics=["assertions"],
        cases=[
            Case(id="c1", input="hi", vars={"q": "hi"}, assert_=[Assertion(type="equals", value="hello")])
        ],
    )
    p = save_suite(s, tmp_path / "s.yaml")
    data = yaml.safe_load(p.read_text())
    assert data["target"]["kind"] == "model_prompt"
    assert data["cases"][0]["assert"][0]["type"] == "equals"
    assert load_suite(p).model_dump() == s.model_dump()
