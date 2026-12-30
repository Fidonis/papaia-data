"""The suggestion document: the only thing Data takes from a model answer (d&a 1.10; DAT-05).

`schemas/data-suggestion-1.json` (JSON Schema 2020-12, closed): the id of one
metric, the id of one of its dimensions, or an abstention. `SCHEMA` is the same
document; a test keeps both equal. The model is asked for this format without
its patterns (`REQUEST_SCHEMA`), because not every provider of the gateway
takes a `pattern` in the schema of an answer; they are checked here. Nothing
relies on the model or on the gateway honouring the format: every answer is
read here, strictly, and anything else is discarded (DAT-05-A4, M-03):

- the message content is exactly one JSON object (surrounding white space
  only), at most `MAX_CONTENT` characters; no code fence, no free text, no
  second document;
- it passes the schema: exactly the three fields, ids of the declared form;
- it is consistent: an abstention names nothing, a suggestion names a metric.

Whether the named metric exists and whether the person may see it is decided
by the caller against the person's own list (`papaia_data.suggest.api`). The
content of a discarded answer is never logged, returned or audited.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Final

from jsonschema import Draft202012Validator

__all__ = [
    "MAX_CONTENT",
    "REQUEST_SCHEMA",
    "SCHEMA",
    "SCHEMA_NAME",
    "Abstain",
    "Invalid",
    "Suggested",
    "read",
]

SCHEMA_NAME: Final = "data_suggestion"
MAX_CONTENT: Final = 2048
SCHEMA: Final[dict[str, Any]] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://schemas.papaia.dev/data-suggestion-1.json",
    "title": "papaia Data suggestion document",
    "description": (
        "The only answer Data takes from a language model for a question: the id of one "
        "existing metric and one of its dimensions, or an abstention. Never a query, "
        "never a value."
    ),
    "type": "object",
    "additionalProperties": False,
    "required": ["kennzahl", "dimension", "enthaltung"],
    "properties": {
        "kennzahl": {
            "type": ["string", "null"],
            "maxLength": 64,
            "pattern": "^[a-z0-9-]{1,64}$(?![\\s\\S])",
        },
        "dimension": {
            "type": ["string", "null"],
            "maxLength": 63,
            "pattern": "^[a-z_][a-z0-9_]{0,62}$(?![\\s\\S])",
        },
        "enthaltung": {"type": "boolean"},
    },
}


def _without_patterns(node: Any) -> Any:
    """`node` of a schema without the keyword `pattern`, on every level."""
    if isinstance(node, dict):
        return {key: _without_patterns(value) for key, value in node.items() if key != "pattern"}
    if isinstance(node, list):
        return [_without_patterns(value) for value in node]
    return node


# What the gateway gets. `SCHEMA` stays the document every answer is checked with.
REQUEST_SCHEMA: Final[dict[str, Any]] = _without_patterns(SCHEMA)
_VALIDATOR: Final = Draft202012Validator(SCHEMA)
_METRIC: Final = re.compile(r"[a-z0-9-]{1,64}")
_DIMENSION: Final = re.compile(r"[a-z_][a-z0-9_]{0,62}")


@dataclass(frozen=True)
class Suggested:
    """A well-formed suggestion; not yet checked against what the person may see."""

    metric: str
    dimension: str | None


@dataclass(frozen=True)
class Abstain:
    """The model found no fitting metric (DAT-05-A3)."""


@dataclass(frozen=True)
class Invalid:
    """Not a suggestion document; `reason` is a fixed word, never a part of the answer."""

    reason: str


def _reject_constant(name: str) -> object:
    raise ValueError(f"constant {name} is not JSON")


def _document(content: object) -> dict[str, Any] | Invalid:
    """The JSON object of the content, checked against the schema."""
    if not isinstance(content, str) or len(content) > MAX_CONTENT:
        return Invalid("not_a_document")
    text = content.strip()
    if not text.startswith("{") or not text.endswith("}"):
        return Invalid("not_a_document")
    try:
        document = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return Invalid("not_a_document")
    if not isinstance(document, dict) or not _VALIDATOR.is_valid(document):
        return Invalid("schema")
    return document


def read(content: object) -> Suggested | Abstain | Invalid:
    """The suggestion in a model's message content, or why it is none."""
    document = _document(content)
    if isinstance(document, Invalid):
        return document
    metric, dimension = document["kennzahl"], document["dimension"]
    if document["enthaltung"]:
        named = metric is not None or dimension is not None
        return Invalid("inconsistent") if named else Abstain()
    if metric is None:
        return Invalid("inconsistent")
    # The schema patterns again, as whole matches: no trailing line break.
    whole = _METRIC.fullmatch(metric) and (dimension is None or _DIMENSION.fullmatch(dimension))
    return Suggested(metric, dimension) if whole else Invalid("schema")
