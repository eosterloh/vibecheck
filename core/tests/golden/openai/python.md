# Migration report: SKU mentions (`eval_sku_mentions`)

Source: OpenAI Evals. Imported 2026-10-13. Suite `sku-mentions`.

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
| mentions_sku | python | x-openai.unmapped | unmapped | python grader requires --allow-python (runs sandboxed, no network) |

## Unmapped and flagged fields

Nothing was silently dropped.

- unmapped `mentions_sku` (python): python grader requires --allow-python (runs sandboxed, no network)

## Historical runs

No runs were included in this bundle.

## Next steps

1. Review the generated suite, then run `evalbot validate`.
2. Run `evalbot run --suite <suite.yaml>`. With no API key, recorded outputs are replayed (`target.replay: fallback`).
3. To score your own service, switch the target to `kind: http`.
