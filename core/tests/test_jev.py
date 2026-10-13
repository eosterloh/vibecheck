from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from evalcore.models import GateConfig
from evalcore.stats.jev import JevGate, build_payload

from helpers import make_run


def runs() -> tuple[list, list]:
    ids = [f"c{i:02d}" for i in range(30)]
    base = [
        make_run(
            {"faithfulness": {c: 0.95 for c in ids}, "context_recall": {c: 0.9 for c in ids}}, label="base"
        )
        for _ in range(3)
    ]
    pr = [
        make_run(
            {"faithfulness": {c: 0.70 for c in ids}, "context_recall": {c: 0.5 for c in ids}}, label="pr"
        )
    ]
    return base, pr


def jev_reply(content: dict) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content)}}]})


def test_no_key_falls_back_to_stats(tmp_path: Path) -> None:
    base, pr = runs()
    gate = JevGate(cache_dir=tmp_path).decide(base, pr, GateConfig(bootstrap=300))
    assert gate.decider == "stats"
    assert gate.verdict == "fail"
    assert any("OPENROUTER_API_KEY" in n for n in gate.notes)


def test_jev_decides_and_is_cached(tmp_path: Path) -> None:
    base, pr = runs()
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        assert body["model"] == "typesafe/jev-router"
        assert request.headers["Authorization"] == "Bearer test-key"
        payload = json.loads(body["messages"][1]["content"])
        assert payload["task"] == "llm_eval_regression_gate"
        return jev_reply(
            {
                "overall": {
                    "verdict": "fail",
                    "confidence": 0.93,
                    "reasoning": "Faithfulness dropped well beyond noise.",
                },
                "metrics": {
                    "faithfulness": {
                        "verdict": "fail",
                        "confidence": 0.95,
                        "reasoning": "big drop",
                        "cited_cases": ["c03", "c07"],
                    },
                    "context_recall": {"verdict": "fail", "confidence": 0.8, "reasoning": "recall fell"},
                },
            }
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gate = JevGate(api_key="test-key", cache_dir=tmp_path, client=client)
    result = gate.decide(base, pr, GateConfig(bootstrap=300))
    assert result.decider == "jev"
    assert result.confidence == pytest.approx(0.93)
    by = {m.metric: m for m in result.metrics}
    assert [c.case_id for c in by["faithfulness"].cited_cases] == ["c03", "c07"]
    assert by["context_recall"].verdict == "warn"  # warn-only metric: jev cannot fail it
    again = gate.decide(base, pr, GateConfig(bootstrap=300))
    assert len(calls) == 1
    assert any("cache" in n for n in again.notes)


def test_jev_override_noted_and_bad_reply_falls_back(tmp_path: Path) -> None:
    base, pr = runs()
    good = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: jev_reply(
                {"overall": {"verdict": "warn"}, "metrics": {"faithfulness": {"verdict": "warn"}}}
            )
        )
    )
    res = JevGate(api_key="k", cache_dir=tmp_path / "a", client=good).decide(
        base, pr, GateConfig(bootstrap=300)
    )
    assert res.verdict == "warn" and res.stats_verdict == "fail"
    assert any("overrode" in n for n in res.notes)

    bad = httpx.Client(transport=httpx.MockTransport(lambda r: jev_reply({"overall": {"verdict": "maybe"}})))
    res = JevGate(api_key="k", cache_dir=tmp_path / "b", client=bad).decide(
        base, pr, GateConfig(bootstrap=300)
    )
    assert res.decider == "stats" and res.verdict == "fail"
    assert any("jev call failed" in n for n in res.notes)

    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    res = JevGate(api_key="k", cache_dir=tmp_path / "c", client=down).decide(
        base, pr, GateConfig(bootstrap=300)
    )
    assert res.decider == "stats"


def test_decider_stats_skips_jev(tmp_path: Path) -> None:
    base, pr = runs()
    client = httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("jev must not be called")))
    res = JevGate(api_key="k", cache_dir=tmp_path, client=client).decide(
        base, pr, GateConfig(decider="stats", bootstrap=300)
    )
    assert res.decider == "stats"


def test_payload_contents() -> None:
    base, pr = runs()
    from evalcore.stats import StatsGate

    stats = StatsGate().decide(base, pr, GateConfig(bootstrap=300))
    payload = build_payload(stats, base, pr, GateConfig())
    assert {m["metric"] for m in payload["metrics"]} >= {"faithfulness", "context_recall"}
    assert len(payload["per_case_deltas"]["faithfulness"]) == 15
    assert payload["history"]["faithfulness"] == [0.95, 0.95, 0.95]
