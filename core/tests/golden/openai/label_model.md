# Migration report: Sentiment labels (`eval_sentiment_labels`)

Source: OpenAI Evals. Imported 2026-10-13. Suite `sentiment-labels`.

## Target

The target is a placeholder to edit (or switch to `kind: http`). It uses model `gpt-4o-mini` and a single user message `{{ input }}`.

## Counts

| Status | Count |
| --- | --- |
| mapped | 1 |
| approximated | 0 |
| unmapped | 0 |

## Graders

| OpenAI grader | Type | Maps to | Status | Notes |
| --- | --- | --- | --- | --- |
| sentiment | label_model | grader.sentiment | mapped |  |

## Unmapped and flagged fields

Nothing was silently dropped.

No fields were left unmapped.

## Historical runs

No runs were included in this bundle.

## Next steps

1. Review the generated suite, then run `evalbot validate`.
2. Run `evalbot run --suite <suite.yaml>`. With no API key, recorded outputs are replayed (`target.replay: fallback`).
3. To score your own service, switch the target to `kind: http`.
