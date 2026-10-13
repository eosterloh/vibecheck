"""Re-run judge calibration: `uv run python core/calibration/calibrate.py [--judge default]`.

Same as `evalbot calibrate`; writes core/calibration/REPORT.md.
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from evalcore import llm
from evalcore.calibration import run_calibration

HERE = Path(__file__).resolve().parent


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--labels", type=Path, default=HERE / "labels.jsonl")
    ap.add_argument("--judge", default="default")
    ap.add_argument("--samples", type=int, default=2)
    ap.add_argument("--out", type=Path, default=HERE / "REPORT.md")
    args = ap.parse_args()
    report = asyncio.run(run_calibration(args.labels, llm.resolve_model(args.judge), samples=args.samples))
    args.out.write_text(report.markdown)
    print(report.markdown)


if __name__ == "__main__":
    main()
