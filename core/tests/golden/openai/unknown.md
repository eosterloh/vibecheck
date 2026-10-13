# Migration report: Human preference (`eval_human_pref`)

Source: OpenAI Evals. Imported 2026-10-13. Suite `human-preference`.

## Target

The target is a placeholder to edit (or switch to `kind: http`). It uses model `gpt-4o-mini` and a single user message `{{ input }}`.

## Counts

| Status | Count |
| --- | --- |
| mapped | 0 |
| approximated | 0 |
| unmapped | 1 |

## Graders

| OpenAI grader | Type | Maps to | Status | Notes |
| --- | --- | --- | --- | --- |
| human_pref | pairwise | x-openai.unmapped | unmapped | unsupported grader type 'pairwise' |

## Unmapped and flagged fields

Nothing was silently dropped.

- unmapped `human_pref` (pairwise): unsupported grader type 'pairwise'

## Historical runs

No runs were included in this bundle.

## Next steps

1. Review the generated suite, then run `evalbot validate`.
2. Run `evalbot run --suite <suite.yaml>`. With no API key, recorded outputs are replayed (`target.replay: fallback`).
3. To score your own service, switch the target to `kind: http`.
