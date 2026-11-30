"""The evidence store: contract tests against the double and against PostgreSQL.

Like the definition store, every contract test runs against `MemoryEvidence`
(`make test`) and against `PostgresEvidence` on a throwaway server (marker
`db`, `make test-db`). The database tests drop and recreate the schema `data`.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import asyncpg
import pytest
from evidence_double import MemoryEvidence
from test_definitions_store import _reset, _settings

from papaia_data.definitions.store import PostgresStore
from papaia_data.sources.evidence import Evidence, EvidenceStore, protect
from papaia_data.sources.evidence_store import PostgresEvidence

type Scenario = Callable[[EvidenceStore], Awaitable[None]]
type Runner = Callable[[Scenario], None]


def _postgres(
    scenario: Scenario, *, raw: Callable[[PostgresStore], Awaitable[None]] | None = None
) -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        store = PostgresStore(settings)
        await store.open()
        try:
            await scenario(PostgresEvidence(store))
            if raw is not None:
                await raw(store)
        finally:
            await store.close()

    asyncio.run(main())


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def using(request: pytest.FixtureRequest) -> Runner:
    if request.param == "postgres":
        return _postgres
    return lambda scenario: asyncio.run(scenario(MemoryEvidence()))


def _evidence(sub: str = "anna", *, complete: bool = True) -> Evidence:
    return Evidence(
        id=str(uuid.uuid4()),
        sub=sub,
        kind="collection",
        catalog_id="qdrant",
        entry_version="1.0.0",
        content_hash="sha256:" + "b" * 64,
        operations=("get_collection_info", "list_collections"),
        invocations=(
            {"tool": "list_collections", "arguments": {}},
            {"tool": "get_collection_info", "arguments": {"collection": protect("wissen-alle")}},
        ),
        selection={"dimension": None, "filters": [], "query": None},
        executed_at=datetime(2026, 11, 23, 8, 0, 0, 123000, tzinfo=UTC),
        rows_read=1,
        complete=complete,
        correlation_id="0b7e5d3c-2a19-4f68-9e4d-3c2b1a0f9e8d",
    )


def test_evidence_is_read_back_as_written(using: Runner) -> None:
    async def scenario(store: EvidenceStore) -> None:
        written = _evidence(complete=False)
        await store.add(written)
        assert await store.get(written.id) == written
        assert await store.get(str(uuid.uuid4())) is None

    using(scenario)


@pytest.mark.db
def test_evidence_is_never_changed() -> None:
    written = _evidence()

    async def scenario(store: EvidenceStore) -> None:
        await store.add(written)

    async def change(store: PostgresStore) -> None:
        with pytest.raises(asyncpg.RestrictViolationError, match="never changed"):
            await store.pool.execute("UPDATE data.evidence SET rows_read = 0")
        with pytest.raises(asyncpg.UniqueViolationError):
            await PostgresEvidence(store).add(written)

    _postgres(scenario, raw=change)
