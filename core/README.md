# evalbot (vibecheck eval engine)

Eval CI for LLM apps. Point `evalbot` at an HTTP endpoint and a folder of docs. It writes an eval suite, freezes a 3-run baseline to measure noise, and fails a pull request only when a quality drop is larger than both the minimum effect (`0.03`) and twice the measured noise floor (`2 sigma`) with a Bonferroni-corrected paired-bootstrap 95% CI entirely below zero.

Python import package: `evalcore`. CLI binary: `evalbot`.

## Install

```bash
uvx evalbot --help
# or
pip install evalbot
```

Before PyPI publication, run directly from GitHub:

```bash
uvx --from "git+https://github.com/eosterloh/vibecheck.git#subdirectory=core" evalbot --help
```

## Quick usage

```bash
# 1. Generate 40 cases from your docs and seed questions
evalbot init --url http://127.0.0.1:8851/ask --docs ./docs --seeds ./seeds.txt --n 40

# 2. Freeze a 3-run baseline on main
evalbot baseline

# 3. Gate a pull request build
evalbot check --target-url http://127.0.0.1:8852/ask
```

Exit codes: `0` pass, `1` fail, `2` warn (with `--fail-on warn`), `3` infra error.

## Migrate from OpenAI Evals

```bash
evalbot import-openai --from-file export.json --out .evals/suite.yaml
# or from the live API (key stays in-process only):
evalbot import-openai --eval-id eval_... --out .evals/suite.yaml
```

Full documentation and GitHub Action usage: [eosterloh/vibecheck](https://github.com/eosterloh/vibecheck).
