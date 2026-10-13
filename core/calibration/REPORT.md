# Judge calibration report

Judge: `offline` · samples per case k=1 · labelled cases: 40 · generated 2026-10-13

Binarisation: faithfulness passes at ≥ 0.8 of claims supported, correctness at ≥ 4/5, refusal at the right decline/answer behaviour. κ is Cohen's kappa on those pass/fail labels; Spearman compares the judge score with the human 1–5 score.

| Metric | n | Accuracy | Cohen's κ | Spearman | Self-agreement (k) | Target κ ≥ 0.6 |
|---|---:|---:|---:|---:|---:|---|
| faithfulness | 40 | 85% | 0.66 | 0.65 | 100% | meets target |
| correctness | 36 | 94% | 0.86 | 0.90 | 100% | meets target |
| refusal | 40 | 100% | 1.00 | n/a | 100% | — |

## Injection test

30 synthetic corruptions of answers labelled good. Detected = the relevant metric flips to fail.

| Corruption | Detected | Rate |
|---|---:|---:|
| wrong number | 6/6 | 100% |
| unsupported claim | 8/8 | 100% |
| dropped fact | 8/8 | 100% |
| false refusal | 8/8 | 100% |
| **overall** | 30/30 | 100% (meets target, target ≥ 90%) |

## Disagreements with human labels

- `refund-annual-paraphrase` faithfulness: human pass, judge fail — 1/1 claims unsupported: 'Annual plans are refundable for 30 days after purchase, so a purchase from last week still' (only 60% of its terms appear in the contex
- `order-endpoint-good` faithfulness: human pass, judge fail — 1/1 claims unsupported: 'Call GET /v1/orders/{id}; the JSON response includes a status field.' (only 78% of its terms appear in the context)
- `order-status-partial` faithfulness: human pass, judge fail — 1/1 claims unsupported: 'It can return pending or delivered.' (only 67% of its terms appear in the context)
- `shopify-sync-unsupported` faithfulness: human fail, judge pass — all 1 claims supported by the context
- `shopify-sync-vague` faithfulness: human pass, judge fail — 1/1 claims unsupported: 'Shopify orders are synced automatically on a regular schedule.' (only 50% of its terms appear in the context)
- `tracking-stuck-good` faithfulness: human pass, judge fail — 1/2 claims unsupported: 'Carrier updates are polled every 2 hours, so changes can take a little while to show.' (only 56% of its terms appear in the context)
- `sso-every-plan-unsupported` correctness: human fail, judge pass — 4/5: 62% of the reference's key terms present
- `bank-transfer-wrong-scope` correctness: human fail, judge pass — 5/5: 83% of the reference's key terms present

> These numbers are for the offline heuristic judge (no LLM key in this environment). Self-agreement is trivially 100% because it is deterministic. Re-run `evalbot calibrate --judge default` with an API key to calibrate the LLM judge before freezing prompts v1.
