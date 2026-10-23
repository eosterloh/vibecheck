# How gating works

The gate compares a pull request run with the baseline runs of the same suite, paired by case.

A score metric **fails** when the mean drop is larger than both the minimum effect (default 0.03) and twice the measured noise floor, and the paired bootstrap interval sits entirely below zero. A drop whose interval is entirely below zero but smaller than that threshold is a **warn**. Anything else is a **pass**. A confidence interval that merely crosses zero is not a warn: that rule was a large source of false alarms on unchanged binary scores.

Latency warns or fails on the p95 limits and is warn-only unless you gate it.

Missing data does not pass. A gated metric with no paired cases, a large share of judge errors, a suite hash mismatch, or a baseline scored by a different judge than the pull request is an infra error (exit 3). The scorecard says why.

**jev** is optional. `gate.decider: auto` uses the stats rule even if `OPENROUTER_API_KEY` is set. Set `decider: jev` or `EVALBOT_JEV=1` to call it. The overall verdict is never better than the worst merged metric. A significant fail moves only when jev's confidence clears `jev_override_confidence` (default 0.9).

The letter on the scorecard: **A** improved, **B** within noise, **C** warning, **F** real regression, **I** infra error (not a pass).

The GitHub App loads `.evals/suite.yaml` from the **base** branch. A pull request that changes cases, metrics, the judge, or the gate config is an infra error. The preview URL is chosen by the host from the deployment, not by the suite file.
