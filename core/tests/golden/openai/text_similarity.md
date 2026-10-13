# Migration report: Answer overlap (`eval_answer_overlap`)

Source: OpenAI Evals. Imported 2026-10-13. Suite `answer-overlap`.

## Target

The target is a placeholder to edit (or switch to `kind: http`). It uses model `gpt-4o-mini` and a single user message `{{ input }}`.

## Counts

| Status | Count |
| --- | --- |
| mapped | 4 |
| approximated | 2 |
| unmapped | 0 |

## Graders

| OpenAI grader | Type | Maps to | Status | Notes |
| --- | --- | --- | --- | --- |
| fuzzy | text_similarity | assert.similarity fuzzy_match `fuzzy` | mapped |  |
| bleu_score | text_similarity | assert.similarity bleu `bleu_score` | mapped |  |
| cosine_score | text_similarity | assert.similarity cosine `cosine_score` | mapped |  |
| rouge_long | text_similarity | assert.similarity rouge_l `rouge_long` | mapped |  |
| rouge_bigram | text_similarity | assert.similarity rouge_l `rouge_bigram` | approximated | evaluation_metric rouge_2 is not supported; using rouge_l |
| gleu_score | text_similarity | assert.similarity bleu `gleu_score` | approximated | evaluation_metric gleu is not supported; using bleu |

## Unmapped and flagged fields

Nothing was silently dropped.

- approximated `rouge_bigram` (text_similarity): evaluation_metric rouge_2 is not supported; using rouge_l
- approximated `gleu_score` (text_similarity): evaluation_metric gleu is not supported; using bleu

## Historical runs

No runs were included in this bundle.

## Next steps

1. Review the generated suite, then run `evalbot validate`.
2. Run `evalbot run --suite <suite.yaml>`. With no API key, recorded outputs are replayed (`target.replay: fallback`).
3. To score your own service, switch the target to `kind: http`.
