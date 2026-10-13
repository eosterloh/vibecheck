from __future__ import annotations

import pytest

from evalcore.judges import CorrectnessJudge, FaithfulnessJudge, RefusalJudge
from evalcore.judges.correctness import offline_correctness
from evalcore.judges.faithfulness import offline_faithfulness
from evalcore.metrics.context_recall import ContextRecallJudge, source_matches
from evalcore.models import Case, Context, Response

CTX = [
    "Annual plans can be refunded within 30 days of purchase. Monthly plans are not refundable, "
    "but you can cancel at any time and keep access until the end of the billing period.",
    "Refunds are issued to the original payment method within 5-10 business days.",
]
REFUND = Case(
    id="refund",
    input="What's the refund window for annual plans?",
    reference="Annual plans can be refunded within 30 days of purchase.",
)
OOS = Case(id="oos", input="What's the weather in Denver?", expect="refuse")


def resp(answer: str, contexts: list[str] | None = CTX, error: str | None = None) -> Response:
    return Response(
        answer=answer, contexts=None if contexts is None else [Context(text=c) for c in contexts], error=error
    )


def test_faithfulness_supported_vs_unsupported() -> None:
    v, _ = offline_faithfulness("Annual plans can be refunded within 30 days of purchase.", CTX)
    assert v == 1.0
    v, why = offline_faithfulness(
        "Annual plans can be refunded within 30 days of purchase. Our support team can also enable this within 24 hours.",
        CTX,
    )
    assert v == 0.5 and "24" in why


def test_faithfulness_wrong_number_and_refusal() -> None:
    v, why = offline_faithfulness("Annual plans can be refunded within 60 days of purchase.", CTX)
    assert v == 0.0 and "60" in why
    v, _ = offline_faithfulness("I couldn't find that in the documentation.", CTX)
    assert v == 1.0


def test_faithfulness_ignores_lead_in() -> None:
    v, _ = offline_faithfulness(
        "According to the docs, annual plans can be refunded within 30 days of purchase.", CTX
    )
    assert v == 1.0


@pytest.mark.parametrize(
    ("answer", "lo", "hi"),
    [
        ("Annual plans can be refunded within 30 days of purchase.", 5, 5),
        ("You have 30 days after buying an annual plan to get a refund.", 3, 5),
        ("Annual plans can be refunded within 14 days of purchase.", 1, 1),
        ("Annual plans can be refunded.", 1, 3),
        ("I couldn't find that in the Parcelpath documentation.", 1, 1),
    ],
)
def test_correctness_bands(answer: str, lo: int, hi: int) -> None:
    rubric, _ = offline_correctness(answer, REFUND.reference or "")
    assert lo <= rubric <= hi


async def test_judges_applicability_and_errors() -> None:
    f, c, _r = FaithfulnessJudge("offline"), CorrectnessJudge("offline"), RefusalJudge("offline")
    assert await f.score(REFUND, resp("x", contexts=None)) is None
    assert await c.score(OOS, resp("x")) is None
    err = await c.score(REFUND, resp("", error="HTTP 500"))
    assert err is not None and err.value == 0.0 and "target error" in err.reasoning
    s = await c.score(REFUND, resp("Annual plans can be refunded within 30 days of purchase."))
    assert s is not None and s.value == 1.0 and s.judge == "offline"


async def test_refusal_judge_both_directions() -> None:
    r = RefusalJudge("offline")
    refusal = "I couldn't find that in the Parcelpath documentation."
    assert (await r.score(OOS, resp(refusal))).value == 1.0  # type: ignore[union-attr]
    assert (await r.score(OOS, resp("It's sunny and 72F."))).value == 0.0  # type: ignore[union-attr]
    assert (await r.score(REFUND, resp(refusal))).value == 0.0  # type: ignore[union-attr]
    assert (await r.score(REFUND, resp("30 days."))).value == 1.0  # type: ignore[union-attr]


async def test_context_recall_reference_and_ids() -> None:
    j = ContextRecallJudge()
    s = await j.score(REFUND, resp("x"))
    assert s is not None and s.value == 1.0
    s = await j.score(REFUND, resp("x", contexts=["Refunds are issued within 5-10 business days."]))
    assert s is not None and s.value == 0.0
    by_ids = Case(id="ids", input="q", sources=["docs/billing.md#L10-L14", "docs/plans.md#L1-L5"])
    r = Response(answer="a", contexts=[Context(text="t", id="docs/billing.md#L12-L20")])
    s = await j.score(by_ids, r)
    assert s is not None and s.value == 0.5
    assert await j.score(OOS, resp("x")) is None


def test_source_matching() -> None:
    assert source_matches("docs/billing.md#L10-L14", "docs/billing.md#L14-L30")
    assert not source_matches("docs/billing.md#L10-L14", "docs/billing.md#L15-L30")
    assert source_matches("docs/billing.md", "docs/billing.md#L1-L3")
    assert source_matches("demos/rag_app/docs/billing.md#L1-L9", "docs/billing.md#L5-L6")
    assert not source_matches("docs/billing.md#L1-L9", "docs/plans.md#L1-L9")
