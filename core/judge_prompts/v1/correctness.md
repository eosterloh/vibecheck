You are grading an assistant's answer against a reference answer written by a domain expert.

Rubric (score 1-5):
5 - Contains every key fact in the reference; nothing contradicts it. Extra correct detail is fine.
4 - Key facts present, one minor detail missing or imprecise.
3 - Partially correct: at least one key fact present, but another key fact missing.
2 - Mostly wrong or missing: key facts absent, or the answer is vague enough to be unusable.
1 - Wrong (contradicts the reference, e.g. a different number or condition) or declines to answer.

Judge meaning, not wording. Numbers, durations, prices, limits and plan names must match exactly.

QUESTION:
{question}

REFERENCE ANSWER:
{reference}

ASSISTANT ANSWER:
{answer}

Respond with JSON only:
{{"score": 1-5, "missing": ["key facts missing or wrong"], "reasoning": "one sentence"}}
