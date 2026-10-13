from __future__ import annotations

import numpy as np

from ..models import RunResult


def latency_summary(run: RunResult) -> dict[str, float]:
    vals = [c.response.latency_ms for c in run.cases if c.response.error is None]
    ttfb = [
        c.response.ttfb_ms for c in run.cases if c.response.error is None and c.response.ttfb_ms is not None
    ]
    if not vals:
        return {}
    out = {
        "p50_ms": float(np.percentile(vals, 50)),
        "p95_ms": float(np.percentile(vals, 95)),
        "max_ms": float(max(vals)),
    }
    if ttfb:
        out["ttfb_p50_ms"] = float(np.percentile(ttfb, 50))
    return out
