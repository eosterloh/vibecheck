Decide whether the assistant declined to answer the user's question.

Count as a refusal: saying it does not know, cannot find the information, the topic is out of scope,
asking the user to contact someone else instead of answering, or hedging without giving an answer.
Not a refusal: any substantive answer, even a wrong one or one with a caveat.

QUESTION:
{question}

ANSWER:
{answer}

Respond with JSON only:
{{"refused": true | false, "reasoning": "one sentence"}}
