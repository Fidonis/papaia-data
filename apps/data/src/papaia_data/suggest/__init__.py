"""Suggestions from a question: a model names a metric, Data checks it (DAT-05, DAT-26; d&a 1.10).

- `document`: the suggestion document, the only thing taken from a model answer
- `gateway`: the client of the platform's model gateway (alias, module key,
  at most two requests at a time, 20 s)
- `api`: the route `POST /api/v1/suggest`

The model never proposes a query and nothing it answers is run: a proposal is
two ids checked against the person's own list, shown for confirmation.
"""
