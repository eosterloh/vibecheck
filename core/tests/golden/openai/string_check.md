# Migration report: City answers (`eval_city_answers`)

Source: OpenAI Evals. Imported 2026-10-13. Suite `city-answers`.

## Target

The target is a placeholder to edit (or switch to `kind: http`). It uses model `gpt-4o-mini` and a single user message `{{ input }}`.

## Counts

| Status | Count |
| --- | --- |
| mapped | 4 |
| approximated | 1 |
| unmapped | 0 |

## Graders

| OpenAI grader | Type | Maps to | Status | Notes |
| --- | --- | --- | --- | --- |
| exact_city | string_check | assert.equals `exact_city` | mapped |  |
| not_the_distractor | string_check | assert.not_equals `not_the_distractor` | mapped |  |
| mentions_city | string_check | assert.contains `mentions_city` | mapped |  |
| mentions_city_ci | string_check | assert.contains_ci `mentions_city_ci` | mapped |  |
| json_city | string_check | assert.equals `json_city` | approximated | grader input is '{{ sample.output_json.city }}', not `{{ sample.output_text }}`; compared against the full answer text |

## Unmapped and flagged fields

Nothing was silently dropped.

- approximated `json_city` (string_check): grader input is '{{ sample.output_json.city }}', not `{{ sample.output_text }}`; compared against the full answer text

## Historical runs

No runs were included in this bundle.

## Next steps

1. Review the generated suite, then run `evalbot validate`.
2. Run `evalbot run --suite <suite.yaml>`. With no API key, recorded outputs are replayed (`target.replay: fallback`).
3. To score your own service, switch the target to `kind: http`.
