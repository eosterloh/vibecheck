from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from evalcore.models import CaseDelta, GateConfig, GateResult, MetricVerdict
from evalcore.stats.jev import JevGate, build_payload, decision_cache_key, merge_decision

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


def test_auto_does_not_treat_the_judge_key_as_opt_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-judge-key")
    base, pr = runs()
    client = httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("jev must not be called")))
    gate = JevGate(cache_dir=tmp_path, client=client).decide(base, pr, GateConfig(bootstrap=200))
    assert gate.decider == "stats"
    assert gate.verdict == "fail"
    assert any("does not select jev" in n for n in gate.notes)


def test_selected_jev_without_a_key_falls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    base, pr = runs()
    gate = JevGate(cache_dir=tmp_path).decide(base, pr, GateConfig(decider="jev", bootstrap=200))
    assert gate.decider == "stats"
    assert gate.verdict == "fail"
    assert any("no API key" in n for n in gate.notes)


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
    result = gate.decide(base, pr, GateConfig(decider="jev", bootstrap=300))
    assert result.decider == "jev"
    assert result.confidence == pytest.approx(0.93)
    by = {m.metric: m for m in result.metrics}
    assert [c.case_id for c in by["faithfulness"].cited_cases] == ["c03", "c07"]
    assert by["context_recall"].verdict == "warn"  # warn-only metric: jev cannot fail it
    again = gate.decide(base, pr, GateConfig(decider="jev", bootstrap=300))
    assert len(calls) == 1
    assert any("cache" in n for n in again.notes)


def test_jev_cannot_overturn_a_significant_fail_without_confidence(tmp_path: Path) -> None:
    base, pr = runs()
    low = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: jev_reply(
                {
                    "overall": {"verdict": "pass", "confidence": 0.99},
                    "metrics": {"faithfulness": {"verdict": "warn", "confidence": 0.4}},
                }
            )
        )
    )
    res = JevGate(api_key="k", cache_dir=tmp_path / "a", client=low).decide(
        base, pr, GateConfig(decider="jev", bootstrap=300)
    )
    assert res.stats_verdict == "fail"
    assert res.verdict == "fail"
    assert res.exit_code() == 1
    by = {m.metric: m for m in res.metrics}
    assert by["faithfulness"].verdict == "fail"
    assert any("significant fail" in n for n in res.notes)

    high = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: jev_reply(
                {
                    "overall": {"verdict": "warn", "confidence": 0.96},
                    "metrics": {
                        "faithfulness": {"verdict": "warn", "confidence": 0.97, "reasoning": "noise"}
                    },
                }
            )
        )
    )
    res = JevGate(api_key="k", cache_dir=tmp_path / "high", client=high).decide(
        base, pr, GateConfig(decider="jev", bootstrap=300, jev_override_confidence=0.9)
    )
    assert res.verdict == "warn"
    assert any("overrode" in n for n in res.notes)


def test_jev_override_noted_and_bad_reply_falls_back(tmp_path: Path) -> None:
    base, pr = runs()
    cfg = GateConfig(decider="jev", bootstrap=300)
    bad = httpx.Client(transport=httpx.MockTransport(lambda r: jev_reply({"overall": {"verdict": "maybe"}})))
    res = JevGate(api_key="k", cache_dir=tmp_path / "b", client=bad).decide(base, pr, cfg)
    assert res.decider == "stats" and res.verdict == "fail"
    assert any("jev call failed" in n for n in res.notes)

    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    res = JevGate(api_key="k", cache_dir=tmp_path / "c", client=down).decide(base, pr, cfg)
    assert res.decider == "stats"


def _metric(name: str, verdict: str, *, gated: bool = True, borderline: bool = False) -> MetricVerdict:
    return MetricVerdict(
        metric=name,
        gated=gated,
        verdict=verdict,  # type: ignore[arg-type]
        base_mean=0.9,
        pr_mean=0.7,
        delta=-0.2,
        ci_low=-0.3,
        ci_high=-0.1,
        noise_floor=0.0,
        threshold=0.03,
        n_cases=30,
        borderline=borderline,
        cited_cases=[CaseDelta(case_id="c0", base=0.9, pr=0.7, delta=-0.2)],
    )


def _stats(*metrics: MetricVerdict, verdict: str = "fail", infra: bool = False) -> GateResult:
    return GateResult(
        verdict=verdict,  # type: ignore[arg-type]
        stats_verdict=verdict,  # type: ignore[arg-type]
        metrics=list(metrics),
        base_runs=3,
        pr_runs=1,
        suite_name="suite",
        infra=infra,
    )


def test_overall_cannot_beat_per_metric_verdicts() -> None:
    stats = _stats(_metric("faithfulness", "fail"))
    merged = merge_decision(
        stats,
        {"overall": {"verdict": "pass", "confidence": 0.99}, "metrics": {}},
        {"per_case_deltas": {}},
        cached=False,
    )
    assert merged.verdict == "fail"
    assert merged.exit_code() == 1
    assert any("cannot be better" in n for n in merged.notes)


def test_borderline_and_warn_can_change_without_the_confidence_bar() -> None:
    borderline = _stats(_metric("faithfulness", "fail", borderline=True), verdict="fail")
    merged = merge_decision(
        borderline,
        {"overall": {"verdict": "pass"}, "metrics": {"faithfulness": {"verdict": "pass"}}},
        {"per_case_deltas": {"faithfulness": [{"case_id": "c0", "base": 0.9, "pr": 0.7, "delta": -0.2}]}},
        cached=False,
    )
    assert merged.metrics[0].verdict == "pass"
    assert merged.verdict == "pass"

    warned = _stats(_metric("faithfulness", "warn"), verdict="warn")
    merged = merge_decision(
        warned,
        {"overall": {"verdict": "pass"}, "metrics": {"faithfulness": {"verdict": "pass"}}},
        {"per_case_deltas": {}},
        cached=False,
    )
    assert merged.verdict == "pass"


def test_clear_pass_is_not_rewritten() -> None:
    stats = _stats(_metric("faithfulness", "pass"), verdict="pass")
    merged = merge_decision(
        stats,
        {
            "overall": {"verdict": "fail", "confidence": 0.99},
            "metrics": {"faithfulness": {"verdict": "fail"}},
        },
        {"per_case_deltas": {}},
        cached=False,
    )
    assert merged.metrics[0].verdict == "pass"
    assert merged.verdict == "pass"
    assert any("not borderline" in n for n in merged.notes)


def test_prompt_version_is_part_of_the_cache_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert decision_cache_key("m", {"a": 1}, "v1") != decision_cache_key("m", {"a": 1}, "v2")
    base, pr = runs()
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return jev_reply({"overall": {"verdict": "fail", "confidence": 0.9}, "metrics": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gate = JevGate(api_key="k", cache_dir=tmp_path, client=client)
    cfg = GateConfig(decider="jev", bootstrap=200)
    gate.decide(base, pr, cfg)
    import evalcore.stats.jev as jev_mod

    monkeypatch.setattr(jev_mod, "SYSTEM_PROMPT_VERSION", "v-test")
    gate.decide(base, pr, cfg)
    assert len(calls) == 2


def test_evalbot_jev_env_opts_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVALBOT_JEV", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "from-env")
    base, pr = runs()
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Authorization"])
        return jev_reply({"overall": {"verdict": "fail"}, "metrics": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = JevGate(cache_dir=tmp_path, client=client).decide(base, pr, GateConfig(bootstrap=200))
    assert res.decider == "jev"
    assert seen == ["Bearer from-env"]


def test_jev_skips_an_infra_error(tmp_path: Path) -> None:
    base, pr = runs()
    pr = [pr[0].model_copy(update={"suite_hash": "other"})]
    client = httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("jev must not be called")))
    res = JevGate(api_key="k", cache_dir=tmp_path, client=client).decide(
        base, pr, GateConfig(decider="jev", bootstrap=200)
    )
    assert res.infra is True
    assert res.decider == "stats"
    assert res.exit_code() == 3
    assert any("infra" in n.lower() for n in res.notes)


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
