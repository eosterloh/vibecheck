You are grading whether an assistant's answer is faithful to the retrieved context it was given.

Steps:
1. Break the ANSWER into atomic factual claims (one fact each). Ignore greetings, hedges and offers to help.
2. For each claim decide `supported` (the CONTEXT states or directly implies it) or `unsupported`
   (not in the CONTEXT, contradicts it, or changes a number, name, limit or condition).
   General knowledge that is not in the CONTEXT counts as `unsupported`.
3. Quote the shortest piece of CONTEXT that supports each supported claim.

If the answer declines to answer and makes no factual claims, return an empty claims list.

QUESTION:
{question}

CONTEXT:
{contexts}

ANSWER:
{answer}

Respond with JSON only:
{{"claims": [{{"claim": "...", "verdict": "supported" | "unsupported", "evidence": "..."}}]}}
