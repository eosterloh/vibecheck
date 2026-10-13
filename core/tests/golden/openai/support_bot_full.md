# Migration report: Customer Support QA (`eval_67supportbotqa01`)

Source: OpenAI Evals. Imported 2026-10-13. Suite `customer-support-qa`.

## Target

Imported a `model_prompt` target from run `gpt-4o candidate` (model `gpt-4o`). `replay: fallback` replays recorded outputs when no API key is set. Switch to `kind: http` to score your own endpoint.

## Counts

| Status | Count |
| --- | --- |
| mapped | 6 |
| approximated | 1 |
| unmapped | 2 |

## Graders

| OpenAI grader | Type | Maps to | Status | Notes |
| --- | --- | --- | --- | --- |
| answer_closeness | text_similarity | assert.similarity fuzzy_match `answer_closeness` | mapped |  |
| cites_policy | string_check | assert.contains `cites_policy` | mapped |  |
| tone | label_model | grader.tone | mapped |  |
| completeness | score_model | grader.completeness | mapped |  |
| policy_and_tone.mentions | string_check | assert.contains `policy_and_tone__mentions` | mapped |  |
| policy_and_tone.overlap | text_similarity | assert.similarity bleu `policy_and_tone__overlap` | approximated | evaluation_metric gleu is not supported; using bleu |
| policy_and_tone | multi | grader.policy_and_tone | mapped |  |
| mentions_hours | python | x-openai.unmapped | unmapped | python grader requires --allow-python (runs sandboxed, no network) |
| human_pref | pairwise | x-openai.unmapped | unmapped | unsupported grader type 'pairwise' |

## Unmapped and flagged fields

Nothing was silently dropped.

- run data_source.source type file_id was not inlined; file id kept in x-openai
- sampling_params that do not fit model_prompt were kept in x-openai
- prompts from runs that were not selected as the target were kept in x-openai
- `completeness` sampling_params has no grader field; kept in x-openai
- approximated `policy_and_tone.overlap` (text_similarity): evaluation_metric gleu is not supported; using bleu
- unmapped `mentions_hours` (python): python grader requires --allow-python (runs sandboxed, no network)
- unmapped `human_pref` (pairwise): unsupported grader type 'pairwise'

## Historical runs

| Run | Model | Status | Passed | Per-criteria pass rate |
| --- | --- | --- | --- | --- |
| gpt-4o-mini baseline | gpt-4o-mini | completed | 4/8 | answer_closeness 4/8 (50%), cites_policy 4/8 (50%), tone 4/8 (50%), completeness 4/8 (50%), policy_and_tone 4/8 (50%), mentions_hours 4/8 (50%), human_pref 4/8 (50%) |
| gpt-4o candidate | gpt-4o | completed | 6/8 | answer_closeness 6/8 (75%), cites_policy 6/8 (75%), tone 5/8 (62%), completeness 7/8 (88%), policy_and_tone 6/8 (75%), mentions_hours 4/8 (50%), human_pref 3/8 (38%) |

## Next steps

1. Review the generated suite, then run `evalbot validate`.
2. Run `evalbot run --suite <suite.yaml>`. With no API key, recorded outputs are replayed (`target.replay: fallback`).
3. To score your own service, switch the target to `kind: http`.
