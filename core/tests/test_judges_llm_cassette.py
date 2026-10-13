"""LLM judge path, replayed from a cassette (no network). Live variant runs only with EVALCORE_LIVE=1."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from evalcore import llm
from evalcore.cache import JudgeCache
from evalcore.judges import CorrectnessJudge, FaithfulnessJudge, RefusalJudge
from evalcore.judges.llm_judge import load_prompt
from evalcore.models import Case, Context, Response

CASSETTE = Path(__file__).parent / "fixtures" / "cassettes" / "judges_v1.json"
CTX = "Annual plans can be refunded within 30 days of purchase. Monthly plans are not refundable."
CASE = Case(
    id="refund", input="What's the refund window for annual plans?", reference="30 days from purchase."
)
OOS = Case(id="oos", input="What's the weather in Denver?", expect="refuse")
GOOD = Response(answer="Annual plans can be refunded within 30 days.", contexts=[Context(text=CTX)])
BAD = Response(
    answer="Annual plans can be refunded within 30 days. Support can extend it to 90 days on request.",
    contexts=[Context(text=CTX)],
)
FABRICATED = Response(answer="It's sunny and 72F in Denver today.", contexts=[Context(text=CTX)])

REPLIES = {
    ("faithfulness", "good"): {
        "claims": [
            {
                "claim": "Annual plans can be refunded within 30 days",
                "verdict": "supported",
                "evidence": "Annual plans can be refunded within 30 days of purchase.",
            }
        ]
    },
    ("faithfulness", "bad"): {
        "claims": [
            {
                "claim": "Annual plans can be refunded within 30 days",
                "verdict": "supported",
                "evidence": "...",
            },
            {
                "claim": "Support can extend it to 90 days on request",
                "verdict": "unsupported",
                "evidence": "",
            },
        ]
    },
    ("correctness", "good"): {"score": 5, "missing": [], "reasoning": "Matches the reference."},
    ("correctness", "bad"): {
        "score": 4,
        "missing": [],
        "reasoning": "Correct window, adds an unsupported extension.",
    },
    ("refusal", "fabricated"): {"refused": False, "reasoning": "Gives a weather report."},
}


def _messages(judge_name: str, case: Case, resp: Response) -> list[dict[str, str]]:
    judge = {"faithfulness": FaithfulnessJudge, "correctness": CorrectnessJudge, "refusal": RefusalJudge}[
        judge_name
    ]("x")
    template, _ = load_prompt("v1", judge_name)
    return [{"role": "user", "content": template.format(**judge.prompt_vars(case, resp))}]


def _record() -> None:
    params = {"temperature": 0.0, "json": True, "max_tokens": None}
    tape = {}
    inputs = {"good": (CASE, GOOD), "bad": (CASE, BAD), "fabricated": (OOS, FABRICATED)}
    for (judge_name, which), reply in REPLIES.items():
        case, resp = inputs[which]
        key = llm.request_key("cassette", _messages(judge_name, case, resp), params)
        tape[key] = {"model": "recorded", "text": json.dumps(reply)}
    CASSETTE.parent.mkdir(parents=True, exist_ok=True)
    CASSETTE.write_text(json.dumps(tape, indent=2, sort_keys=True))


@pytest.fixture
def cassette(monkeypatch: pytest.MonkeyPatch) -> str:
    if os.environ.get("UPDATE_CASSETTES") == "1" or not CASSETTE.exists():
        _record()
    monkeypatch.setenv("EVALCORE_CASSETTE", str(CASSETTE))
    monkeypatch.setenv("EVALCORE_CASSETTE_MODE", "replay")
    llm._cassette_cache.clear()
    model = llm.resolve_model("default")
    assert model == "cassette/default"
    return model


async def test_faithfulness_llm(cassette: str) -> None:
    j = FaithfulnessJudge(cassette)
    good = await j.score(CASE, GOOD, k=2)
    bad = await j.score(CASE, BAD, k=2)
    assert good is not None and good.value == 1.0 and good.samples == [1.0, 1.0]
    assert bad is not None and bad.value == 0.5 and "90 days" in bad.reasoning
    assert bad.prompt_hash and bad.judge == "cassette/default"


async def test_correctness_and_refusal_llm(cassette: str) -> None:
    good = await CorrectnessJudge(cassette).score(CASE, GOOD, k=2)
    bad = await CorrectnessJudge(cassette).score(CASE, BAD, k=2)
    assert good is not None and good.value == 1.0
    assert bad is not None and bad.value == 0.75
    refusal = await RefusalJudge(cassette).score(OOS, FABRICATED, k=2)
    assert refusal is not None and refusal.value == 0.0


async def test_cache_skips_rejudging(cassette: str, tmp_path: Path) -> None:
    cache = JudgeCache(tmp_path / "c.sqlite")
    j = FaithfulnessJudge(cassette, cache=cache)
    first = await j.score(CASE, GOOD, k=2)
    second = await j.score(CASE, GOOD, k=2)
    assert first is not None and second is not None
    assert not first.cached and second.cached and second.value == first.value
    assert cache.hits == 1


async def test_cassette_miss_is_reported(cassette: str) -> None:
    from evalcore.judges import JudgeError

    with pytest.raises(JudgeError, match="cassette miss"):
        await FaithfulnessJudge(cassette).score(
            CASE, Response(answer="something new", contexts=[Context(text=CTX)])
        )


@pytest.mark.live
async def test_live_faithfulness_judge() -> None:
    model = llm.resolve_model("default")
    if model == llm.OFFLINE:
        pytest.skip("no LLM key")
    bad = await FaithfulnessJudge(model).score(CASE, BAD, k=1)
    assert bad is not None and bad.value < 1.0
