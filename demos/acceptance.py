"""Week-1 acceptance run: generate a suite from the demo docs, baseline the good app, gate every broken variant.

    uv run python demos/acceptance.py            # full run (no-op variant repeated 10x)
    uv run python demos/acceptance.py --quick    # CI-sized (no-op repeated 3x)

Starts one demo server per variant (demos/broken_variants.yaml), drives the real `evalbot` CLI, and writes
scorecards + ACCEPTANCE.md under demo_out/. Exit code 0 only if every acceptance criterion holds.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import yaml

from evalcore.models import GateResult
from evalcore.report import render_markdown
from evalcore.suite_io import load_run

ROOT = Path(__file__).resolve().parents[1]
DEMOS = ROOT / "demos"
EVALBOT = str(Path(sys.executable).parent / "evalbot")

# What the plan's acceptance criteria require from each variant.
EXPECT = {
    "top_k_1": "block",
    "degraded_prompt": "block",
    "small_model": "block",
    "slow_500ms": "latency_warn",
    "noop": "pass",
}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.contextmanager
def servers(variants: list[dict], log_dir: Path) -> Iterator[dict[str, str]]:
    procs: list[subprocess.Popen[bytes]] = []
    urls: dict[str, str] = {}
    log_dir.mkdir(parents=True, exist_ok=True)
    try:
        for v in variants:
            port = free_port()
            env = {**os.environ, **{k: str(val) for k, val in (v.get("env") or {}).items()}}
            log = (log_dir / f"{v['name']}.log").open("wb")
            procs.append(
                subprocess.Popen(
                    [sys.executable, "-m", "rag_app", "--host", "127.0.0.1", "--port", str(port)],
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    cwd=ROOT,
                )
            )
            urls[v["name"]] = f"http://127.0.0.1:{port}"
        deadline = time.time() + 30
        for name, url in urls.items():
            while True:
                try:
                    if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.time() > deadline:
                    raise RuntimeError(f"server for {name} did not start; see {log_dir / (name + '.log')}")
                time.sleep(0.2)
        yield urls
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            with contextlib.suppress(subprocess.TimeoutExpired):
                p.wait(timeout=5)


def evalbot(*args: str) -> int:
    print(f"$ evalbot {' '.join(args)}", flush=True)
    return subprocess.run([EVALBOT, *args], cwd=ROOT).returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="No-op variant repeated 3x instead of 10x.")
    ap.add_argument("--out", type=Path, default=ROOT / "demo_out")
    ap.add_argument("--n", type=int, default=40)
    args = ap.parse_args()

    out: Path = args.out
    evals = out / ".evals"
    cards = out / "scorecards"
    shutil.rmtree(cards, ignore_errors=True)
    cards.mkdir(parents=True, exist_ok=True)
    variants = yaml.safe_load((DEMOS / "broken_variants.yaml").read_text())["variants"]
    by_name = {v["name"]: v for v in variants}
    noop_repeats = 3 if args.quick else 10
    suite = evals / "suite.yaml"
    baseline = evals / "baseline.json"

    with servers(variants, out / "logs") as urls:
        good = f"{urls['baseline']}/ask"
        t0 = time.perf_counter()
        rc = evalbot(
            "init",
            "--docs",
            "demos/rag_app/docs",
            "--seeds",
            "demos/seeds.txt",
            "--url",
            good,
            "--n",
            str(args.n),
            "--seed",
            "7",
            "--name",
            "parcelpath-docs",
            "--out",
            str(suite),
            "--force",
        )
        init_s = time.perf_counter() - t0
        if rc != 0:
            return 3
        if evalbot("validate", str(suite)) != 0:
            return 3
        if evalbot("baseline", "--suite", str(suite), "--target-url", good, "--out", str(baseline)) != 0:
            return 3

        results: dict[str, list[GateResult]] = {}
        for name in EXPECT:
            if name not in by_name:
                print(f"variant {name} missing from broken_variants.yaml", file=sys.stderr)
                return 3
            repeats = noop_repeats if name == "noop" else 1
            for i in range(repeats):
                path = cards / (f"{name}.json" if repeats == 1 else f"{name}-{i + 1}.json")
                runs_dir = cards / "runs" / path.stem
                evalbot(
                    "check",
                    "--suite",
                    str(suite),
                    "--baseline",
                    str(baseline),
                    "--target-url",
                    f"{urls[name]}/ask",
                    "--out",
                    str(path),
                    "--format",
                    "table",
                    "--save-runs",
                    str(runs_dir),
                )
                gate = GateResult.model_validate_json(path.read_text())
                pr_runs = [load_run(p) for p in sorted(runs_dir.glob("*.json"))]
                path.with_suffix(".md").write_text(render_markdown(gate, pr=pr_runs))
                results.setdefault(name, []).append(gate)

    suite_cases = len(yaml.safe_load(suite.read_text())["cases"])
    rows, ok_all = [], True
    for name, gates in results.items():
        expect = EXPECT[name]
        fails = sorted({m.metric for g in gates for m in g.metrics if m.verdict == "fail" and m.gated})
        warns = sorted({m.metric for g in gates for m in g.metrics if m.verdict == "warn"})
        if expect == "block":
            ok = all(g.verdict == "fail" for g in gates)
            outcome = f"blocked on {', '.join(fails)}" if ok else "NOT blocked"
        elif expect == "latency_warn":
            lat = all(
                any(m.metric == "latency" and m.verdict in ("warn", "fail") for m in g.metrics) for g in gates
            )
            ok = lat and all(g.verdict != "fail" for g in gates)
            outcome = "latency warn, no gated failure" if ok else f"verdicts {[g.verdict for g in gates]}"
        else:
            non_pass = sum(1 for g in gates if g.verdict != "pass")
            ok = non_pass <= max(1, len(gates) // 10)
            outcome = f"{non_pass} non-pass in {len(gates)} repeats"
        ok_all &= ok
        rows.append((name, expect, outcome, ", ".join(warns) or "—", "yes" if ok else "**NO**"))
    size_ok = 30 <= suite_cases <= 60
    ok_all &= size_ok

    lines = [
        "# Week-1 acceptance run",
        "",
        f"Suite: {suite_cases} cases generated in {init_s:.1f}s from `demos/rag_app/docs` + `demos/seeds.txt` "
        f"({'within' if size_ok else 'OUTSIDE'} the 30-60 target). Baseline: 3 runs of the good app. Judge: offline "
        "heuristics unless an LLM key is set.",
        "",
        "| Variant | Expected | Outcome | Warnings | Meets criterion |",
        "|---|---|---|---|---|",
        *[f"| {a} | {b} | {c} | {d} | {e} |" for a, b, c, d, e in rows],
        "",
        f"Overall: {'all criteria met' if ok_all else 'criteria NOT met'}. "
        f"Scorecards: `{cards.relative_to(ROOT) if cards.is_relative_to(ROOT) else cards}/`.",
    ]
    (out / "ACCEPTANCE.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    (out / "acceptance.json").write_text(
        json.dumps({"ok": ok_all, "rows": rows, "suite_cases": suite_cases}, indent=2)
    )
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
