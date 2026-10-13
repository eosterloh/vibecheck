# Migration report: Contact fields (`eval_contact_fields`)

Source: OpenAI Evals. Imported 2026-10-13. Suite `contact-fields`.

## Target

The target is a placeholder to edit (or switch to `kind: http`). It uses model `gpt-4o-mini` and a single user message `{{ input }}`.

## Counts

| Status | Count |
| --- | --- |
| mapped | 2 |
| approximated | 1 |
| unmapped | 0 |

## Graders

| OpenAI grader | Type | Maps to | Status | Notes |
| --- | --- | --- | --- | --- |
| field_match.name | text_similarity | assert.similarity fuzzy_match `field_match__name` | approximated | grader input is '{{ sample.output_json.name }}', not `{{ sample.output_text }}`; compared against the full answer text |
| field_match.email | string_check | assert.equals `field_match__email` | mapped |  |
| field_match | multi | grader.field_match | mapped |  |

## Unmapped and flagged fields

Nothing was silently dropped.

- approximated `field_match.name` (text_similarity): grader input is '{{ sample.output_json.name }}', not `{{ sample.output_text }}`; compared against the full answer text

## Historical runs

No runs were included in this bundle.

## Next steps

1. Review the generated suite, then run `evalbot validate`.
2. Run `evalbot run --suite <suite.yaml>`. With no API key, recorded outputs are replayed (`target.replay: fallback`).
3. To score your own service, switch the target to `kind: http`.
