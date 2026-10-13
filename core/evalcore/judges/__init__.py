from __future__ import annotations

from .. import llm
from ..cache import JudgeCache
from ..models import Suite
from .base import Judge
from .correctness import CorrectnessJudge
from .faithfulness import FaithfulnessJudge
from .graders import GraderJudge, compute_multi, ident
from .llm_judge import JudgeError
from .refusal import RefusalJudge

__all__ = [
    "CorrectnessJudge",
    "FaithfulnessJudge",
    "GraderJudge",
    "Judge",
    "JudgeError",
    "RefusalJudge",
    "build_judges",
    "compute_multi",
    "ident",
]


def _grader_model(spec_model: str, judge_model: str) -> str:
    if spec_model in ("default", ""):
        return judge_model
    resolved = llm.resolve_model(spec_model)
    return resolved if llm.has_credentials(resolved) else judge_model


def build_judges(
    suite: Suite, judge_model: str, *, cache: JudgeCache | None = None, allow_python: bool = False
) -> dict[str, Judge]:
    """One judge per scored metric (latency comes from adapter timings; multi graders are derived later)."""
    from ..metrics.context_recall import ContextRecallJudge
    from .assertions import AssertionsJudge

    prompts = suite.judge.prompts
    judges: dict[str, Judge] = {}
    metrics = suite.effective_metrics()
    builtin: dict[str, Judge] = {
        "faithfulness": FaithfulnessJudge(judge_model, prompts=prompts, cache=cache),
        "correctness": CorrectnessJudge(judge_model, prompts=prompts, cache=cache),
        "refusal": RefusalJudge(judge_model, prompts=prompts, cache=cache),
        "context_recall": ContextRecallJudge(),
        "assertions": AssertionsJudge(allow_python=allow_python),
    }
    for m in metrics:
        if m in builtin:
            judges[m] = builtin[m]
    for spec in suite.graders:
        if spec.type != "multi":
            judges[spec.name] = GraderJudge(
                spec, _grader_model(spec.model, judge_model), prompts=prompts, cache=cache
            )
    return judges
