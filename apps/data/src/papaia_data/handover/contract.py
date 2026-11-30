"""The handover object `papaia.data-handover/1` (DAT-17; d&a 1.11, architecture D-04).

The only authoritative description is `schemas/data-handover-1.json`; the
image carries that file and the service checks every object it builds against
it before anything leaves Data. A schema file of another contract version is
refused at the start, an object of another contract version is never sent.

The object is a versioned reference without data: identifiers and versions of
the analysis, its one dataset and its metrics, one chart per metric with the
analysis' chart kind, dimensions and filters, the data class of the analysis
version, the review status and the way back (`return_url`). Nothing of the
source (catalog entry, operation, object, field meanings, fixed filters) and
no value read from it is part of it (DAT-17-A2).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError

from papaia_data.definitions.model import Version

__all__ = ["CONTRACT", "Contract", "ContractError", "NotHandedOver"]

CONTRACT: Final = "papaia.data-handover/1"
REVIEWED: Final = "geprueft"
_MAX_SCHEMA = 256 * 1024
# Operators of an analysis filter and their name in the contract. `ne`, `lt`
# and `gt` have none: such an analysis is not handed over (no silent change).
_OPERATORS: Final = {"eq": "eq", "in": "in", "ge": "gte", "le": "lte"}


class ContractError(Exception):  # noqa: N818 - a refused schema file or object
    """The schema file or an object does not belong to `papaia.data-handover/1`."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class NotHandedOver(Exception):  # noqa: N818 - answered as 422
    """The analysis version cannot be expressed in the contract; `reason` is a fixed word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Contract:
    """Builds and checks handover objects against the schema file."""

    def __init__(self, schema: Mapping[str, Any]) -> None:
        try:
            declared = schema["properties"]["contract_version"]["const"]
        except (KeyError, TypeError):
            declared = None
        if declared != CONTRACT:
            raise ContractError("foreign_contract_version")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError:
            raise ContractError("schema_invalid") from None
        self._validator = Draft202012Validator(schema, format_checker=FormatChecker())

    @classmethod
    def from_file(cls, path: Path) -> Contract:
        try:
            with path.open("rb") as handle:
                raw = handle.read(_MAX_SCHEMA + 1)
        except OSError:
            raise ContractError("schema_unreadable") from None
        if len(raw) > _MAX_SCHEMA:
            raise ContractError("schema_unreadable")
        try:
            schema = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise ContractError("schema_invalid") from None
        if not isinstance(schema, dict):
            raise ContractError("schema_invalid")
        return cls(schema)

    def check(self, document: Mapping[str, Any]) -> None:
        """ContractError unless `document` is a valid object of this contract version."""
        if document.get("contract_version") != CONTRACT:
            raise ContractError("foreign_contract_version")
        if next(self._validator.iter_errors(document), None) is not None:
            raise ContractError("invalid_object")

    def build(
        self,
        analysis: Version,
        metrics: Sequence[Version],
        *,
        key: str,
        public_url: str,
    ) -> dict[str, Any]:
        """The object of one analysis version and the metric versions it uses."""
        datasets = {(m.content["dataset"]["id"], m.content["dataset"]["version"]) for m in metrics}
        if len(datasets) != 1:
            raise NotHandedOver("more_than_one_dataset")
        ((dataset_id, dataset_version),) = datasets
        content = analysis.content
        filters = [_filter(item) for item in content["filters"]]
        refs = [{"id": m.id, "version": m.version} for m in metrics]
        document: dict[str, Any] = {
            "contract_version": CONTRACT,
            "idempotency_key": key,
            "title": content["title"],
            "analysis": {"id": analysis.id, "version": analysis.version},
            "dataset": {"id": dataset_id, "version": dataset_version},
            "metrics": refs,
            "charts": [
                {
                    "kind": content["chart"],
                    "metric": dict(ref),
                    "dimensions": list(content["dimensions"]),
                    "filters": [dict(item) for item in filters],
                }
                for ref in refs
            ],
            "data_class": analysis.data_class,
            "review_status": REVIEWED
            if all(m.status == REVIEWED for m in metrics)
            else "ungeprueft",
            "return_url": f"{public_url}/analyses/{analysis.id}/versions/{analysis.version}",
        }
        self.check(document)
        return document


def _filter(item: Mapping[str, Any]) -> dict[str, Any]:
    operator = _OPERATORS.get(item["op"])
    if operator is None:
        raise NotHandedOver("filter_not_in_contract")
    return {
        "field": item["field"],
        "op": operator,
        "value": item["value"],
        "viewer_changeable": bool(item.get("viewer_changeable", False)),
    }
