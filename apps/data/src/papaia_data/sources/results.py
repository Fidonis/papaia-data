"""Counts read from a reference source, each with its provenance (d&a 1.5, F-D05).

A count is the person's view at the time of reading: it is computed per call
from the source's answers and never stored (ADR 0021). The provenance names
the catalog entry, its version and content hash, the tools that were called
with their arguments (so the call can be repeated as a direct query, DAT-04-A2),
the rows read, whether the reading was complete, the person and the
correlation id that the audit rows of Data and of the source share. Once the
reading is recorded (`papaia_data.sources.evidence`) it also names its
evidence, and every number of the count carries that id (F-D08).

The selection of a reading (one dimension, filters of field, operator and
value) is checked here before any call: unknown keys, fields and operators are
refused, values are typed and bounded. A refusal names a fixed reason, never
the value.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Final

from papaia_kit.errors import ErrorClass

from papaia_data.authz import Caller
from papaia_data.foreign import approval_hash
from papaia_data.sources.errors import SourceError
from papaia_data.sources.gateway import Reading, SourceGateway
from papaia_data.sources.mcp import ToolResult

# d&a 1.7: Data shows no number when a selection reaches more rows than this.
ROW_LIMIT: Final = 10_000
OPERATORS: Final = ("eq", "ne", "in")
MAX_FILTERS: Final = 20
MAX_IN_VALUES: Final = 50
MAX_VALUE: Final = 128
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def instant(moment: datetime) -> str:
    """A moment as the audit rows write it (UTC, milliseconds)."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


@dataclass(frozen=True)
class Invocation:
    """One tool call of a reading, with the arguments the tool server received."""

    tool: str
    arguments: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "arguments": dict(self.arguments)}


@dataclass(frozen=True)
class Provenance:
    """Where a count comes from; no token, no content.

    The arguments of the calls are shown to the reading person only, with the
    answer; what Data keeps is the evidence, without values (`Evidence`).
    """

    catalog_id: str
    entry_version: str
    content_hash: str
    operations: tuple[str, ...]
    invocations: tuple[Invocation, ...]
    rows_read: int
    complete: bool
    sub: str
    correlation_id: str
    as_of: datetime
    evidence_id: str | None = None

    @property
    def calls(self) -> int:
        return len(self.invocations)

    def to_dict(self) -> dict[str, Any]:
        return {
            "catalog_id": self.catalog_id,
            "entry_version": self.entry_version,
            "content_hash": self.content_hash,
            "operations": list(self.operations),
            "calls": self.calls,
            "invocations": [item.to_dict() for item in self.invocations],
            "rows_read": self.rows_read,
            "complete": self.complete,
            "evidence_id": self.evidence_id,
            "sub": self.sub,
            "correlation_id": self.correlation_id,
            "as_of": instant(self.as_of),
        }


@dataclass(frozen=True)
class Group:
    """The count of one value of the dimension; `None` when the person may not see its name."""

    value: str | None
    count: int


@dataclass(frozen=True)
class Count:
    """A count as the person sees it in the source, optionally per value of one dimension."""

    total: int
    dimension: str | None
    groups: tuple[Group, ...]
    sample: tuple[Mapping[str, Any], ...]
    provenance: Provenance

    def evidenced(self, evidence_id: str) -> Count:
        """The same count, its numbers naming the evidence `evidence_id`."""
        return replace(self, provenance=replace(self.provenance, evidence_id=evidence_id))

    def to_dict(self) -> dict[str, Any]:
        # Every number names its evidence: the total and each group (F-D08).
        evidence_id = self.provenance.evidence_id
        return {
            "total": self.total,
            "evidence_id": evidence_id,
            "dimension": self.dimension,
            "groups": [
                {"value": g.value, "count": g.count, "evidence_id": evidence_id}
                for g in self.groups
            ],
            "sample": [dict(item) for item in self.sample],
            "provenance": self.provenance.to_dict(),
        }


class Incomplete(SourceError):  # noqa: N818 - answered as `result_incomplete`
    """More rows than the limit: no number (DAT-04-A4); the provenance says how far it got."""

    def __init__(self, provenance: Provenance) -> None:
        super().__init__(ErrorClass.INVALID_INPUT, "result_incomplete", provenance.correlation_id)
        self.provenance = provenance


@dataclass(frozen=True)
class Filter:
    """One checked filter: the field, the operator and the set of values it names."""

    field: str
    operator: str
    values: frozenset[str]

    def admits(self, value: str | None) -> bool:
        if self.operator == "ne":
            return value not in self.values
        return value in self.values


def _value(raw: object, cid: str) -> str:
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > MAX_VALUE
        or raw != raw.strip()
        or _CONTROL.search(raw)
    ):
        raise SourceError(ErrorClass.INVALID_INPUT, "value", cid)
    return raw


def check_dimension(dimension: object, allowed: str, cid: str) -> str | None:
    """`None` or the one dimension the source offers."""
    if dimension is None:
        return None
    if dimension != allowed:
        raise SourceError(ErrorClass.INVALID_INPUT, "unknown_dimension", cid)
    return allowed


def check_filters(filters: object, allowed: str, cid: str) -> tuple[Filter, ...]:
    """The filters of a selection; only `allowed` as field, only the fixed operators."""
    if not isinstance(filters, Sequence) or isinstance(filters, str | bytes):
        raise SourceError(ErrorClass.INVALID_INPUT, "filters", cid)
    if len(filters) > MAX_FILTERS:
        raise SourceError(ErrorClass.INVALID_INPUT, "filters", cid)
    checked: list[Filter] = []
    for item in filters:
        if not isinstance(item, Mapping) or set(item) != {"field", "operator", "value"}:
            raise SourceError(ErrorClass.INVALID_INPUT, "filter_shape", cid)
        if item["field"] != allowed:
            raise SourceError(ErrorClass.INVALID_INPUT, "unknown_field", cid)
        operator = item["operator"]
        if operator not in OPERATORS:
            raise SourceError(ErrorClass.INVALID_INPUT, "operator", cid)
        raw = item["value"]
        if operator == "in":
            if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_IN_VALUES:
                raise SourceError(ErrorClass.INVALID_INPUT, "value", cid)
            values = frozenset(_value(v, cid) for v in raw)
        else:
            values = frozenset({_value(raw, cid)})
        checked.append(Filter(allowed, operator, values))
    return tuple(checked)


def admitted(filters: Sequence[Filter], value: str | None) -> bool:
    """True when `value` passes every filter (a conjunction)."""
    return all(item.admits(value) for item in filters)


def changed(cid: str) -> SourceError:
    """The source answered outside its declared shape: shown as a changed source."""
    return SourceError(ErrorClass.CONTRACT_MISMATCH, "source_answer", cid)


def structured(answer: ToolResult, cid: str) -> Mapping[str, Any]:
    """The object a tool answered.

    The structured content when the tool sends one, else its only text part
    as a JSON object (tool servers that predate structured content). Anything
    else is a changed source.
    """
    if answer.structured is not None:
        return answer.structured
    texts = [part.get("text") for part in answer.content if part.get("type") == "text"]
    if len(texts) == 1 and isinstance(texts[0], str):
        try:
            parsed = json.loads(texts[0])
        except ValueError:
            raise changed(cid) from None
        if isinstance(parsed, dict):
            return parsed
    raise changed(cid)


def count_value(raw: object, cid: str) -> int:
    """A count the source reports: a non-negative integer, never a boolean."""
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise changed(cid)
    return raw


class Run:
    """The calls of one reading of one person on one catalog entry.

    Each call is a gateway call of its own (exchange, schema check, audit row).
    An entry whose approval hash changes between two calls gives no number: what
    it offers changed. Its state and its callers alone do not.
    """

    def __init__(self, gateway: SourceGateway, caller: Caller, entry_id: str) -> None:
        self._gateway = gateway
        self._caller = caller
        self._entry_id = entry_id
        self._readings: list[Reading] = []
        self._invocations: list[Invocation] = []
        self.as_of = gateway.now()
        # Rows of the source the reading went through, for the provenance.
        self.rows = 0

    def read(self, tool: str, arguments: dict[str, Any]) -> Mapping[str, Any]:
        """The object tool `tool` answered for `arguments`."""
        cid = self._caller.correlation_id
        reading = self._gateway.read(self._caller, self._entry_id, tool, arguments)
        if self._readings and (
            approval_hash(reading.source.entry.data)
            != approval_hash(self._readings[0].source.entry.data)
        ):
            raise SourceError(ErrorClass.CONFLICT, "source_changed_while_reading", cid)
        self._readings.append(reading)
        self._invocations.append(Invocation(tool, dict(arguments)))
        return structured(reading.result, cid)

    def provenance(self, *, complete: bool = True) -> Provenance:
        """Where the reading comes from; only after at least one call."""
        source = self._readings[0].source
        return Provenance(
            catalog_id=source.id,
            entry_version=source.entry.version,
            content_hash=source.entry.content_hash,
            operations=tuple(sorted({reading.tool for reading in self._readings})),
            invocations=tuple(self._invocations),
            rows_read=self.rows,
            complete=complete,
            sub=self._caller.sub,
            correlation_id=self._caller.correlation_id,
            as_of=self.as_of,
        )

    def incomplete(self) -> Incomplete:
        """The refusal of a reading beyond the row limit, with how far it got."""
        return Incomplete(self.provenance(complete=False))
