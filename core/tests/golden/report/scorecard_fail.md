## evalbot: FAIL — 1 real regression: faithfulness

**Grade F.** Real regression.

**parcelpath-docs** · PR (1 run) vs baseline (3 runs) · decided by stats rule

| Metric | Baseline | PR | Δ | 95% CI | Noise floor | Verdict |
|---|---:|---:|---:|---|---:|---|
| faithfulness (gated) | 0.981 | 0.702 | −0.279 | −0.352 … −0.207 | 0.011 | **FAIL · real regression** |
| correctness (gated) | 0.874 | 0.869 | −0.005 | −0.021 … +0.012 | 0.014 | pass · within noise |
| refusal (gated) | 0.900 | 0.975 | +0.075 | +0.025 … +0.125 | 0.000 | pass · improved |
| latency p95 | 58 ms | 561 ms | +503 ms | ×9.10 … ×10.40 | — | warn (warn-only) |

### What changed
- **faithfulness** (fail): Δ −0.279 (95% CI −0.352…−0.207) beyond threshold 0.030 (noise floor 0.011)
  - `refund-window-annual` 1.00 → 0.50
- **latency** (warn): p95 +867% (+503 ms) (warn-only metric)
  - `api-rate-limit` 41 → 562 ms

Improved: refusal.

<sub>Real vs noise: a metric fails only when the drop is larger than both the minimum effect and twice the measured noise floor (3 baseline runs + judge self-consistency) and the paired-bootstrap CI is entirely below zero.</sub>

> jev unavailable (OPENROUTER_API_KEY not set): the stats rule decided
