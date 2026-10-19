"""Jinja templates that ship in a suite must not be able to execute Python."""

from __future__ import annotations

import pytest
from jinja2.exceptions import SecurityError

from evalcore.adapters.model_prompt import ModelPromptAdapter
from evalcore.judges.graders import GraderJudge
from evalcore.models import Case, GraderSpec, Message, ModelPromptTarget, Response

# Unsandboxed Jinja runs this. SandboxedEnvironment refuses the attribute walk.
_PAYLOAD = "{{ cycler.__init__.__globals__.os.popen('echo pwned').read() }}"


def test_model_prompt_template_is_sandboxed() -> None:
    target = ModelPromptTarget(
        model="offline",
        input_messages=[Message(role="user", content=_PAYLOAD)],
    )
    adapter = ModelPromptAdapter(target)
    with pytest.raises(SecurityError):
        adapter._messages(Case(id="c1", input="hi"))


def test_grader_template_is_sandboxed() -> None:
    spec = GraderSpec(
        name="tone",
        type="score_model",
        input=[Message(role="user", content=_PAYLOAD)],
    )
    judge = GraderJudge(spec, "offline")
    with pytest.raises(SecurityError):
        judge._messages(Case(id="c1", input="hi"), Response(answer="ok"))


def test_sandboxed_grader_still_renders_item_fields() -> None:
    spec = GraderSpec(
        name="tone",
        type="score_model",
        input=[Message(role="user", content="Q {{ input }} / {{ item.topic }}")],
    )
    judge = GraderJudge(spec, "offline")
    messages = judge._messages(Case(id="c1", input="hello", vars={"topic": "refunds"}), Response(answer="ok"))
    assert messages[0]["content"] == "Q hello / refunds"
