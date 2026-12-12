/** Display copy. The product name is provisional and lives in config.ts + this file. */

import { GITHUB_APP_INSTALL_URL, GITHUB_APP_SLUG, GITHUB_REPO_URL, PRODUCT_NAME } from "../lib/config";

export type ScorecardRow = {
  metric: string;
  baseline: string;
  pr: string;
  delta: string;
  ci: string;
  floor: string;
  verdict: string;
  tone: "pass" | "warn" | "fail";
};

export type DemoPrShape = {
  id: string;
  label: string;
  grade: "B" | "F" | "C";
  status: "pass" | "fail" | "warn";
  headline: string;
  trigger: string;
  summaryLine: string;
  rows: ScorecardRow[];
  citedCase?: string;
};

export const copy = {
  productName: PRODUCT_NAME,
  githubAppSlug: GITHUB_APP_SLUG,
  installUrl: GITHUB_APP_INSTALL_URL,
  repoUrl: GITHUB_REPO_URL,
  tagline: "Eval gate on every LLM pull request. Blocks real regressions, ignores noise.",
  heroBody:
    "Point vibecheck at an HTTP endpoint and a folder of docs. It writes an eval suite, freezes a 3-run baseline, and posts a sticky scorecard comment plus a GitHub check run on every pull request.",
  gradeHelp: "F is a real regression. C is a warning. B is within noise. I means invalid comparison, never a pass.",
  statsPills: [
    "Paired bootstrap (2,000 resamples, Bonferroni)",
    "Measured noise floor (2 sigma across 3 baseline runs + judge SD)",
    "Latency p95 warn-only (>20% and >200 ms)",
  ],
  ctas: {
    installApp: "Install the GitHub App",
    runLocally: "Run it locally in 2 minutes",
    useAction: "Use the GitHub Action (no install)",
  },
  quickstartCommands: `git clone https://github.com/eosterloh/vibecheck.git
cd vibecheck
uv sync

# Start the Parcelpath demo RAG app (no API keys needed)
uv run python -m rag_app --port 8851 &

# Generate 40 eval cases from the docs + 6 real user questions
uv run evalbot init --url http://127.0.0.1:8851/ask \\
  --docs demos/rag_app/docs --seeds demos/seeds.txt --n 40 --seed 7

# Freeze a 3-run baseline, then gate a degraded prompt build
uv run evalbot baseline
PROMPT=degraded uv run python -m rag_app --port 8852 &
uv run evalbot check --target-url http://127.0.0.1:8852/ask`,
  actionSnippet: `name: vibecheck
on: [pull_request]

permissions:
  contents: read
  pull-requests: write

jobs:
  eval:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Start your app preview or local server
        run: ./scripts/start-preview.sh
      - uses: eosterloh/vibecheck@v0.1.0
        with:
          suite: .evals/suite.yaml
          baseline: .evals/baseline.json
          target_url: http://127.0.0.1:8851/ask`,
  /** Real outputs recorded from `uv run python demos/acceptance.py` on the 40-case Parcelpath suite. */
  demoPrs: [
    {
      id: "pass",
      label: "Pass (no-op PR)",
      grade: "B",
      status: "pass",
      headline: "evalbot: PASS - no real regressions",
      trigger: "NOOP=1 (whitespace refactor, identical answers). 0 non-pass in 10 repeats.",
      summaryLine: "parcelpath-docs · PR (1 run) vs baseline (3 runs) · decided by stats rule",
      rows: [
        { metric: "faithfulness (gated)", baseline: "1.000", pr: "1.000", delta: "+0.000", ci: "+0.000 .. +0.000", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "correctness (gated)", baseline: "0.708", pr: "0.701", delta: "-0.007", ci: "-0.028 .. +0.000", floor: "0.000", verdict: "pass · within noise", tone: "pass" },
        { metric: "refusal (gated)", baseline: "0.900", pr: "0.900", delta: "+0.000", ci: "+0.000 .. +0.000", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "context_recall (gated)", baseline: "0.875", pr: "0.875", delta: "+0.000", ci: "+0.000 .. +0.000", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "latency p95", baseline: "61 ms", pr: "66 ms", delta: "+5 ms", ci: "x0.81 .. x1.01", floor: "-", verdict: "pass · within noise", tone: "pass" },
      ],
    },
    {
      id: "blocked",
      label: "Blocked regression (degraded prompt)",
      grade: "F",
      status: "fail",
      headline: "evalbot: FAIL - 1 real regression: faithfulness",
      trigger: "PROMPT=degraded (drops grounding instruction; auto-reran once before deciding).",
      summaryLine: "parcelpath-docs · PR (2 runs) vs baseline (3 runs) · decided by stats rule",
      rows: [
        { metric: "faithfulness (gated)", baseline: "1.000", pr: "0.702", delta: "-0.298", ci: "-0.405 .. -0.206", floor: "0.000", verdict: "FAIL · real regression", tone: "fail" },
        { metric: "correctness (gated)", baseline: "0.708", pr: "0.722", delta: "+0.014", ci: "-0.007 .. +0.045", floor: "0.000", verdict: "pass · within noise", tone: "pass" },
        { metric: "refusal (gated)", baseline: "0.900", pr: "0.900", delta: "+0.000", ci: "-0.125 .. +0.138", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "context_recall (gated)", baseline: "0.875", pr: "0.875", delta: "+0.000", ci: "+0.000 .. +0.000", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "latency p95", baseline: "61 ms", pr: "60 ms", delta: "-1 ms", ci: "x0.88 .. x1.03", floor: "-", verdict: "pass · within noise", tone: "pass" },
      ],
      citedCase:
        "why-did-my-webhook-endpoint-stop-receiving-event (1.00 -> 0.00): 2/2 claims unsupported (numbers 3 and 24 not in retrieved context).",
    },
    {
      id: "latency",
      label: "Latency warning (+500 ms)",
      grade: "C",
      status: "warn",
      headline: "evalbot: WARN - check latency",
      trigger: "SLEEP_MS=500 (adds 500 ms delay; warns on latency p95 without failing quality).",
      summaryLine: "parcelpath-docs · PR (1 run) vs baseline (3 runs) · decided by stats rule",
      rows: [
        { metric: "faithfulness (gated)", baseline: "1.000", pr: "1.000", delta: "+0.000", ci: "+0.000 .. +0.000", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "correctness (gated)", baseline: "0.708", pr: "0.708", delta: "+0.000", ci: "+0.000 .. +0.000", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "refusal (gated)", baseline: "0.900", pr: "0.900", delta: "+0.000", ci: "+0.000 .. +0.000", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "context_recall (gated)", baseline: "0.875", pr: "0.875", delta: "+0.000", ci: "+0.000 .. +0.000", floor: "0.000", verdict: "pass", tone: "pass" },
        { metric: "latency p95", baseline: "61 ms", pr: "567 ms", delta: "+506 ms", ci: "x10.49 .. x11.66", floor: "-", verdict: "warn (warn-only)", tone: "warn" },
      ],
      citedCase: "how-much-does-the-growth-plan-cost-per-month: 48 ms -> 570 ms (+826% p95).",
    },
  ] satisfies DemoPrShape[],
};
