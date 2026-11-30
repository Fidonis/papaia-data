"""Storage of the evidence in `data-db` (table `data.evidence`, migration 0009).

The evidence shares the pool of the definition store, which opens it and
applies the migrations. A row is written once; the database refuses a change.
"""

from __future__ import annotations

from typing import Any

import asyncpg

from papaia_data.definitions.store import PostgresStore
from papaia_data.sources.evidence import Evidence

# Full statements, never assembled from parts.
_INSERT = (
    "INSERT INTO data.evidence (id, sub, kind, catalog_id, entry_version, content_hash,"
    " operations, invocations, selection, executed_at, rows_read, complete, correlation_id)"
    " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)"
)
_SELECT = (
    "SELECT id, sub, kind, catalog_id, entry_version, content_hash, operations,"
    " invocations, selection, executed_at, rows_read, complete, correlation_id"
    " FROM data.evidence WHERE id = $1::uuid"
)


def _evidence(row: asyncpg.Record) -> Evidence:
    return Evidence(
        id=str(row["id"]),
        sub=row["sub"],
        kind=row["kind"],
        catalog_id=row["catalog_id"],
        entry_version=row["entry_version"],
        content_hash=row["content_hash"],
        operations=tuple(row["operations"]),
        invocations=tuple(row["invocations"]),
        selection=row["selection"],
        executed_at=row["executed_at"],
        rows_read=row["rows_read"],
        complete=row["complete"],
        correlation_id=row["correlation_id"],
    )


class PostgresEvidence:
    """`EvidenceStore` on the pool of `PostgresStore`."""

    def __init__(self, store: PostgresStore) -> None:
        self._store = store

    async def add(self, evidence: Evidence) -> None:
        values: tuple[Any, ...] = (
            evidence.id,
            evidence.sub,
            evidence.kind,
            evidence.catalog_id,
            evidence.entry_version,
            evidence.content_hash,
            list(evidence.operations),
            [dict(item) for item in evidence.invocations],
            dict(evidence.selection),
            evidence.executed_at,
            evidence.rows_read,
            evidence.complete,
            evidence.correlation_id,
        )
        await self._store.pool.execute(_INSERT, *values)

    async def get(self, evidence_id: str) -> Evidence | None:
        row = await self._store.pool.fetchrow(_SELECT, evidence_id)
        return None if row is None else _evidence(row)
