"""Evidence of every number, and readings that are never kept (d&a 1.8 F-D08, 1.9 F-D09).

`Readings` runs a reading of a reference source as the calling person and
records its evidence before the number leaves Data: catalog entry, version and
content hash, the tools that were called, the rows read, whether the reading
was complete, the time, the person and the correlation id. Every number of the
count names that evidence (DAT-04). A reading beyond the row limit gives no
number, but its evidence is recorded with `complete: false` (DAT-04-A4).

What Data keeps is the evidence only: no result, no sample, no value of the
source (DAT-04-A5, DAT-07-A1). Every value of a selection and every value
argument of a call is kept as its SHA-256, never as text; with no declared
`werte_speicherbar` for a reference source, no value is storable (d&a 1.9).

There is no result cache, not even per person: every reading calls the source
again with the token of the person who asks (DAT-07-A2). The only caches on the
way are the exchanged tokens, kept per person and audience
(`papaia_data.identity.exchange`).

The sample of an evidence (at most `SAMPLE_LIMIT` rows) is read fresh when the
person opens it, with the person's token, and never stored (DAT-04-A3). It is
a reading of its own that asks the source for no more than the sample needs,
so a reading beyond the row limit has a sample too. The sample of an archive
holds documents (id, title, type); the sample of a collection names the
readable collections, never an entry. The caller names the selection again; it
must give the same protected form as the evidence, so the sample belongs to
exactly the reading the evidence describes. The filters of a selection are an
unordered set: the protected form keeps them sorted.
An evidence is shown to its person only; to anyone else it does not exist.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal, Protocol

from papaia_kit.errors import ErrorClass

from papaia_data.authz import Caller
from papaia_data.sources.catalog import ENTRY_ID
from papaia_data.sources.errors import SourceError
from papaia_data.sources.gateway import SourceGateway
from papaia_data.sources.paperless import DIMENSION as ARCHIVE_DIMENSION
from papaia_data.sources.paperless import PaperlessReader, check_query
from papaia_data.sources.qdrant import DIMENSION as COLLECTION_DIMENSION
from papaia_data.sources.qdrant import QdrantReader
from papaia_data.sources.results import (
    Count,
    Filter,
    Incomplete,
    Provenance,
    check_dimension,
    check_filters,
    instant,
)

__all__ = [
    "EVIDENCE_ID",
    "FORMAT",
    "SAMPLE_LIMIT",
    "Evidence",
    "EvidenceStore",
    "Readings",
    "Selection",
    "protect",
]

FORMAT: Final = "papaia-data.evidence/1"
SAMPLE_LIMIT: Final = 20
EVIDENCE_ID: Final = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
# Arguments whose value Data sets itself, never the person or the source.
_PLAIN_ARGUMENTS: Final = frozenset({"ordering"})

type Kind = Literal["archive", "collection"]
# The reader of a reference source, by the audience of its catalog entry.
_KINDS: Final[dict[str, Kind]] = {"mcp-paperless": "archive", "mcp-qdrant": "collection"}
_SELECTION_KEYS: Final[dict[Kind, frozenset[str]]] = {
    "archive": frozenset({"dimension", "filters", "query"}),
    "collection": frozenset({"dimension", "filters"}),
}
_DIMENSIONS: Final[dict[Kind, str]] = {
    "archive": ARCHIVE_DIMENSION,
    "collection": COLLECTION_DIMENSION,
}


def protect(value: str) -> str:
    """The form in which Data keeps a value: its SHA-256, never the text."""
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _protected(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Arguments of a call with every value text replaced by its SHA-256."""

    def value(key: str, raw: Any) -> Any:
        if isinstance(raw, str):
            return raw if key in _PLAIN_ARGUMENTS else protect(raw)
        if isinstance(raw, Mapping):
            return {k: value(k, v) for k, v in raw.items()}
        if isinstance(raw, list | tuple):
            return [value(key, item) for item in raw]
        return raw

    return {key: value(key, raw) for key, raw in arguments.items()}


@dataclass(frozen=True)
class Selection:
    """A checked selection of a reading: one dimension or none, filters, the archive's query."""

    dimension: str | None
    filters: tuple[Filter, ...]
    query: str | None

    @classmethod
    def check(cls, kind: Kind, raw: object, cid: str) -> Selection:
        """Unknown keys are refused; every part is checked as the reader checks it."""
        if not isinstance(raw, Mapping) or not set(raw) <= _SELECTION_KEYS[kind]:
            raise SourceError(ErrorClass.INVALID_INPUT, "selection", cid)
        allowed = _DIMENSIONS[kind]
        return cls(
            dimension=check_dimension(raw.get("dimension"), allowed, cid),
            filters=check_filters(raw.get("filters", ()), allowed, cid),
            query=check_query(raw.get("query"), cid) if kind == "archive" else None,
        )

    def arguments(self) -> dict[str, Any]:
        """The selection as the reader takes it."""
        filters = [
            {
                "field": item.field,
                "operator": item.operator,
                "value": sorted(item.values) if item.operator == "in" else next(iter(item.values)),
            }
            for item in self.filters
        ]
        return {"dimension": self.dimension, "filters": filters}

    def protected(self) -> dict[str, Any]:
        """The form Data keeps: field and operator as they are, values as SHA-256.

        The filters are sorted, so the same selection always has the same form.
        """
        return {
            "dimension": self.dimension,
            "filters": _sorted_filters(
                {
                    "field": item.field,
                    "operator": item.operator,
                    "values": sorted(protect(value) for value in item.values),
                }
                for item in self.filters
            ),
            "query": None if self.query is None else protect(self.query),
        }


def _sorted_filters(filters: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Protected filters in one order: by field, operator and values."""
    return sorted(
        (dict(item) for item in filters),
        key=lambda item: (item["field"], item["operator"], item["values"]),
    )


def _same_selection(given: Mapping[str, Any], kept: Mapping[str, Any]) -> bool:
    """Whether two protected selections are the same, whatever order the filters came in."""
    if set(given) != set(kept) or not isinstance(kept.get("filters"), list):
        return False
    ordered = {**kept, "filters": _sorted_filters(kept["filters"])}
    return dict(given) == ordered


@dataclass(frozen=True)
class Evidence:
    """What Data keeps of a reading: how it was computed, never what it gave."""

    id: str
    sub: str
    kind: Kind
    catalog_id: str
    entry_version: str
    content_hash: str
    operations: tuple[str, ...]
    invocations: tuple[Mapping[str, Any], ...]
    selection: Mapping[str, Any]
    executed_at: datetime
    rows_read: int
    complete: bool
    correlation_id: str

    @classmethod
    def of(cls, kind: Kind, selection: Selection, provenance: Provenance) -> Evidence:
        return cls(
            id=str(uuid.uuid4()),
            sub=provenance.sub,
            kind=kind,
            catalog_id=provenance.catalog_id,
            entry_version=provenance.entry_version,
            content_hash=provenance.content_hash,
            operations=provenance.operations,
            invocations=tuple(
                {"tool": item.tool, "arguments": _protected(item.arguments)}
                for item in provenance.invocations
            ),
            selection=selection.protected(),
            executed_at=provenance.as_of,
            rows_read=provenance.rows_read,
            complete=provenance.complete,
            correlation_id=provenance.correlation_id,
        )

    def to_dict(self) -> dict[str, Any]:
        moment = instant(self.executed_at)
        return {
            "id": self.id,
            "sub": self.sub,
            "kind": self.kind,
            "catalog_id": self.catalog_id,
            "entry_version": self.entry_version,
            "content_hash": self.content_hash,
            "operations": list(self.operations),
            "invocations": [dict(item) for item in self.invocations],
            "selection": dict(self.selection),
            "executed_at": moment,
            # A reference source names no state column: the state is the
            # time of execution ("Stand: Ausführungszeitpunkt", d&a 1.8).
            "source_as_of": moment,
            "source_as_of_basis": "execution",
            "rows_read": self.rows_read,
            "complete": self.complete,
            "correlation_id": self.correlation_id,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Evidence:
        return cls(
            id=raw["id"],
            sub=raw["sub"],
            kind=raw["kind"],
            catalog_id=raw["catalog_id"],
            entry_version=raw["entry_version"],
            content_hash=raw["content_hash"],
            operations=tuple(raw["operations"]),
            invocations=tuple(raw["invocations"]),
            selection=raw["selection"],
            executed_at=datetime.fromisoformat(raw["executed_at"]),
            rows_read=raw["rows_read"],
            complete=raw["complete"],
            correlation_id=raw["correlation_id"],
        )


class EvidenceStore(Protocol):
    """Where the evidence is kept (`data.evidence`)."""

    async def add(self, evidence: Evidence) -> None: ...
    async def get(self, evidence_id: str) -> Evidence | None: ...


class Readings:
    """Readings of reference sources as the calling person, each with its evidence."""

    def __init__(self, gateway: SourceGateway, store: EvidenceStore) -> None:
        self._gateway = gateway
        self._store = store
        self._archive = PaperlessReader(gateway)
        self._collection = QdrantReader(gateway)

    def _kind(self, caller: Caller, entry_id: object) -> tuple[Kind, str]:
        cid = caller.correlation_id
        if not isinstance(entry_id, str) or not ENTRY_ID.fullmatch(entry_id):
            raise SourceError(ErrorClass.INVALID_INPUT, "malformed_name", cid)
        kind = _KINDS.get(self._gateway.catalog.source(entry_id, cid).audience)
        if kind is None:
            raise SourceError(ErrorClass.FORBIDDEN_OR_NOT_FOUND, "not_a_reference_source", cid)
        return kind, entry_id

    def _read(self, kind: Kind, caller: Caller, entry_id: str, selection: Selection) -> Count:
        if kind == "archive":
            return self._archive.count_documents(
                caller, entry_id, query=selection.query, **selection.arguments()
            )
        return self._collection.count_entries(caller, entry_id, **selection.arguments())

    async def count(self, caller: Caller, entry_id: object, selection: object) -> Count:
        """A fresh count from the source; its evidence is stored before it is returned."""
        kind, entry = self._kind(caller, entry_id)
        chosen = Selection.check(kind, selection, caller.correlation_id)
        try:
            count = await asyncio.to_thread(self._read, kind, caller, entry, chosen)
        except Incomplete as refused:
            evidence = Evidence.of(kind, chosen, refused.provenance)
            await self._store.add(evidence)
            refused.evidence_id = evidence.id
            raise
        evidence = Evidence.of(kind, chosen, count.provenance)
        await self._store.add(evidence)
        return count.evidenced(evidence.id)

    async def evidence(self, caller: Caller, evidence_id: str) -> Evidence:
        """The evidence of the caller; anyone else's is "not there"."""
        found = await self._store.get(evidence_id)
        if found is None or found.sub != caller.sub:
            raise SourceError(
                ErrorClass.FORBIDDEN_OR_NOT_FOUND, "no_evidence", caller.correlation_id
            )
        return found

    async def sample(
        self, caller: Caller, evidence_id: str, selection: object
    ) -> tuple[Mapping[str, Any], ...]:
        """At most `SAMPLE_LIMIT` rows, read now with the caller's token; never stored."""
        cid = caller.correlation_id
        found = await self.evidence(caller, evidence_id)
        chosen = Selection.check(found.kind, selection, cid)
        if not _same_selection(chosen.protected(), found.selection):
            raise SourceError(ErrorClass.INVALID_INPUT, "selection_mismatch", cid)
        return await asyncio.to_thread(self._sample, found.kind, caller, found.catalog_id, chosen)

    def _sample(
        self, kind: Kind, caller: Caller, entry_id: str, selection: Selection
    ) -> tuple[Mapping[str, Any], ...]:
        filters = selection.arguments()["filters"]
        if kind == "archive":
            return self._archive.sample_documents(
                caller, entry_id, filters=filters, query=selection.query, limit=SAMPLE_LIMIT
            )
        return self._collection.sample_collections(
            caller, entry_id, filters=filters, limit=SAMPLE_LIMIT
        )
