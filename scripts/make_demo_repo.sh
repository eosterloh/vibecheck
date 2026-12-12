#!/usr/bin/env bash
# Create eosterloh/vibecheck-demo from demo-repo/ and open the three demo pull requests:
#   1. demo/pass-noop            -> PASS (within noise, Grade B)
#   2. demo/blocked-regression   -> FAIL (faithfulness regression, Grade F)
#   3. demo/latency-warning      -> WARN (latency p95 +500 ms, Grade C)
#
# Usage:
#   ./scripts/make_demo_repo.sh --dry-run   # build locally in a temp dir; does not call gh or push
#   ./scripts/make_demo_repo.sh             # creates the GitHub repo and opens all 3 PRs
#
# Optional env vars:
#   DEMO_REPO=eosterloh/vibecheck-demo      # target owner/name
#   ACTION_REF=v0.1.0                       # git ref for uses: eosterloh/vibecheck@<ref> (default: main)
#   VISIBILITY=public                       # public or private (default: public)

set -euo pipefail

DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help)
      sed -n '2,15p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
SRC_DIR="$ROOT_DIR/demo-repo"
DEMO_REPO="${DEMO_REPO:-eosterloh/vibecheck-demo}"
ACTION_REF="${ACTION_REF:-main}"
VISIBILITY="${VISIBILITY:-public}"

if [[ ! -d "$SRC_DIR" ]]; then
  echo "error: $SRC_DIR not found" >&2
  exit 1
fi

if [[ "$DRY_RUN" -eq 0 ]]; then
  command -v gh >/dev/null 2>&1 || { echo "error: gh CLI is required" >&2; exit 1; }
  gh auth status >/dev/null 2>&1 || { echo "error: run 'gh auth login' first" >&2; exit 1; }
fi

WORKDIR="$(mktemp -d -t vibecheck-demo-XXXXXX)"
if [[ "$DRY_RUN" -eq 0 ]]; then
  trap 'rm -rf "$WORKDIR"' EXIT
fi

cp -R "$SRC_DIR/." "$WORKDIR/"
rm -rf "$WORKDIR/.venv" "$WORKDIR/.evals/.cache" "$WORKDIR/.evals/runs"

# Pin the workflow action ref if requested.
if [[ "$ACTION_REF" != "main" ]]; then
  python3 - "$WORKDIR/.github/workflows/vibecheck.yml" "$ACTION_REF" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text(p.read_text().replace("eosterloh/vibecheck@main", f"eosterloh/vibecheck@{sys.argv[2]}"))
PY
fi

cd "$WORKDIR"
git init -b main >/dev/null
git add .
git commit -m "Initial Parcelpath RAG demo app with vibecheck suite and baseline" >/dev/null

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[dry-run] Created local repo at $WORKDIR"
  echo "[dry-run] Would run: gh repo create $DEMO_REPO --$VISIBILITY --source=. --remote=origin --push"
else
  gh repo create "$DEMO_REPO" "--$VISIBILITY" \
    --description "Demo RAG app showing vibecheck gating pass, blocked regression, and latency warning PRs" \
    --source=. \
    --remote=origin \
    --push
fi

create_pr_branch() {
  local branch="$1"
  local old_line="$2"
  local new_line="$3"
  local commit_msg="$4"
  local pr_title="$5"
  local pr_body="$6"

  git checkout -q main
  git checkout -q -b "$branch"
  python3 - "$WORKDIR/rag_app/defaults.py" "$old_line" "$new_line" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
text = p.read_text()
old, new = sys.argv[2], sys.argv[3]
assert old in text, f"missing expected line: {old!r}"
p.write_text(text.replace(old, new, 1))
PY
  git add rag_app/defaults.py
  git commit -q -m "$commit_msg"

  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] Branch $branch diff:"
    git diff main -- rag_app/defaults.py
    echo "[dry-run] Would push $branch and open PR: $pr_title"
  else
    git push -u origin "$branch"
    gh pr create \
      --repo "$DEMO_REPO" \
      --base main \
      --head "$branch" \
      --title "$pr_title" \
      --body "$pr_body"
  fi
}

create_pr_branch \
  "demo/pass-noop" \
  "DEFAULT_NOOP = False" \
  "DEFAULT_NOOP = True" \
  "Normalize trailing whitespace in answer formatting" \
  "Refactor answer whitespace normalization (expected: PASS)" \
  "Enables the formatting no-op path (\`DEFAULT_NOOP = True\`). Answers stay semantically identical, so vibecheck reports Grade B (PASS, within noise)."

create_pr_branch \
  "demo/blocked-regression" \
  'DEFAULT_PROMPT = "grounded"' \
  'DEFAULT_PROMPT = "degraded"' \
  "Simplify prompt template (removes grounding constraint)" \
  "Simplify system prompt (expected: FAIL / blocked regression)" \
  "Switches \`DEFAULT_PROMPT\` to \`\"degraded\"\` (drops the grounding constraint). vibecheck detects the drop in \`faithfulness\` beyond the noise floor and blocks the PR with Grade F."

create_pr_branch \
  "demo/latency-warning" \
  "DEFAULT_SLEEP_MS = 0.0" \
  "DEFAULT_SLEEP_MS = 500.0" \
  "Add 500 ms synchronous enrichment step" \
  "Add synchronous enrichment lookup (+500 ms, expected: WARN)" \
  "Adds 500 ms per request (\`DEFAULT_SLEEP_MS = 500.0\`). Quality metrics remain unchanged, and vibecheck posts a Grade C latency p95 warning without blocking."

git checkout -q main

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[dry-run] Done. Local demo repo left for inspection at: $WORKDIR"
else
  echo "Created https://github.com/$DEMO_REPO with all three demo pull requests."
fi
