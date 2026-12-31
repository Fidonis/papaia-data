"""Audit of every query and every write through the kit's writer (DAT-25, PLT-19; GV-01, ADR 0024).

Every row Data writes goes into the outbox of `data-db` with the kit's
`AsyncAuditWriter`: a write's row in the transaction of the write, a query's
and a refusal's row in a transaction of its own before the answer leaves. The
delivery loop sends the outbox to `papaia-audit` with the audit client
certificate the core issues for Data (test_audit_delivery.py); without one
the rows wait in the outbox. Data serves no route that reads the audit. A row
never holds content or a token.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest
from audit_double import FakeConnection, FakeIngest, FakePool
from definitions_double import DATASET, MemoryStore
from fastapi.testclient import TestClient
from identity_double import HOLDER, PUBLIC, STUDIO, FakeClock, FakeIssuer, checked, wire
from papaia_kit.audit import AuditEventError, validate_event
from papaia_kit.audit.outbox import OutboxStatements, outbox_ddl
from source_double import ToolServer, entry, operation, serve, write_catalog
from starlette.requests import Request

from papaia_data import audit
from papaia_data.app import Services, create_app
from papaia_data.audit import AuditUnavailable, CallbackTrail, Outbox, fixed_words
from papaia_data.authz import RULES, Caller
from papaia_data.db import migrate
from papaia_data.health import HealthMonitor

CORRELATION = "0b9e8d7c-6a5b-4c3d-9e2f-1a0b9c8d7e6f"
# Searched for in every row: it stands in for search texts, titles and results.
MARK = "Markerwert-5e1f"
# The shapes of the token search of PLT-19-A4 (kit contract audit.md).
TOKEN_SHAPES = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.|Bearer |-----BEGIN |sk-[A-Za-z0-9]{8,}")
_LIST = next(rule for rule in RULES if rule.operation == "list_sources")


def _row(**changes: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "format": "papaia.audit/1",
        "time": "2026-11-23T09:14:03.120Z",
        "correlation_id": CORRELATION,
        "writer": "papaia-data",
        "result": "allowed",
        "event": "operation",
        "role": "server",
        "sub": "3f1a2b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b",
        "identity_kind": "person",
        "service_account": None,
        "azp": "papaia-data-ui",
        "catalog_id": "data.console",
        "operation": "create_dataset",
        "effect": "write",
    }
    row.update(changes)
    return row


def _up() -> HealthMonitor:
    async def up() -> bool:
        return True

    return HealthMonitor(database=up, identity=up)


# --- the kit's writer on data-db --------------------------------------------------


def test_the_kit_statements_run_on_the_tables_of_the_schema_data() -> None:
    sql = OutboxStatements.for_dialect("postgres")
    assert audit.statement(sql.insert) == (
        "INSERT INTO data.audit_outbox (source_seq, created_at, body) VALUES ($1, $2, $3)"
    )
    assert audit.statement(sql.next_seq) == (
        "UPDATE data.audit_outbox_state SET last_source_seq = last_source_seq + 1"
        " WHERE id = 1 RETURNING last_source_seq"
    )
    # The service role may not delete: a delivered row leaves through the
    # release function, front row only (DAT-25-A3).
    assert audit.statement(sql.delete) == "SELECT data.release_audit_row($1)"
    for text in (sql.select_batch, sql.status):
        assert "%s" not in audit.statement(text)
        assert " audit_outbox" not in audit.statement(text)


def test_the_migration_creates_the_outbox_of_the_kit_and_keeps_its_rows() -> None:
    (migration,) = [m for m in migrate.shipped() if m.name.endswith("_audit_outbox.sql")]
    # `outbox_ddl` also lists the tables of the kit's quarantine, which only a writer with
    # `source` uses. Data's writer sets none: a refused row holds the outbox.
    for statement in outbox_ddl("postgres"):
        if "_quarantine" not in statement and "_breaker" not in statement:
            assert audit.statement(statement) in migration.sql
    # Changing and deleting rows is refused by the database (DAT-25-A3).
    for trigger in ("BEFORE UPDATE OR DELETE ON data.audit_outbox\n", "BEFORE TRUNCATE"):
        assert trigger in migration.sql
    # One statement removes at most one row; the service role only inserts.
    assert "REFERENCING OLD TABLE AS gone" in migration.sql
    assert "GRANT SELECT, INSERT ON data.audit_outbox TO data_service" in migration.sql
    assert "SECURITY DEFINER" in migration.sql


def test_the_writer_of_data_sets_no_source() -> None:
    outbox = Outbox(FakePool)
    assert outbox._writer._core.source is None  # noqa: SLF001 - the option under test


def test_no_other_statement_on_the_outbox_is_rewritten() -> None:
    assert audit.statement("DELETE FROM audit_outbox WHERE source_seq >= %s") == (
        "DELETE FROM data.audit_outbox WHERE source_seq >= $1"
    )


def test_a_row_is_written_in_the_transaction_of_its_effect() -> None:
    pool = FakePool()
    outbox = Outbox(lambda: pool)

    async def main() -> None:
        async with pool.acquire() as conn:
            with pytest.raises(RuntimeError, match="effect failed"):
                async with conn.transaction():
                    await outbox.append(conn, _row())
                    raise RuntimeError("effect failed")
            async with conn.transaction():
                await outbox.append(conn, _row())

    asyncio.run(main())
    # The failed effect took its row and its number with it.
    assert [event["source_seq"] for event in pool.events()] == [1]


@pytest.mark.parametrize(
    "extra",
    [
        {"query": f"orders with note {MARK}"},
        {"token": MARK},
        {"detail": {"rows": 3, "text": MARK}},
        {"object_ref": {"type": "dataset", "id": f"eyJhbGciOiJFUzI1NiJ9.{MARK}.c2ln"}},
    ],
)
def test_a_row_with_content_is_refused_and_nothing_is_written(extra: dict[str, Any]) -> None:
    pool = FakePool()
    outbox = Outbox(lambda: pool)
    with pytest.raises(AuditEventError) as refused:
        asyncio.run(outbox.record({**_row(), **extra}))
    assert (pool.rows, pool.last) == ({}, 0)
    assert MARK not in str(refused.value)


def test_fixed_words_are_a_detail_the_outbox_takes() -> None:
    detail = fixed_words({"outcome": "discarded", "reason": "not_visible"})
    assert detail == {"objects": ["outcome.discarded", "reason.not_visible"]}
    pool = FakePool()
    asyncio.run(Outbox(lambda: pool).record(_row(detail=detail)))
    assert [event["detail"] for event in pool.events()] == [detail]


@pytest.mark.parametrize("detail", [{"outcome": "proposal"}, {"step": "dataset"}])
def test_the_route_tests_refuse_a_detail_the_outbox_refuses(detail: dict[str, Any]) -> None:
    # Every test of a route hands its rows to `wire(audit=...)`: the check there is
    # what sends the real detail of each route through the schema (#14).
    taken: list[dict[str, Any]] = []
    with pytest.raises(AuditEventError, match="unknown field"):
        checked(taken.append)(_row(detail=detail))
    assert taken == []


def test_the_sink_writes_from_a_worker_thread_and_never_blocks_the_event_loop() -> None:
    pool = FakePool()
    outbox = Outbox(lambda: pool)
    with pytest.raises(AuditUnavailable):
        outbox.sink(_row())

    async def main() -> None:
        outbox.bind()
        try:
            await asyncio.to_thread(outbox.sink, _row())
            # On the loop it would wait for itself: refused, the caller awaits `record`.
            with pytest.raises(RuntimeError, match="event loop"):
                outbox.sink(_row())
        finally:
            outbox.unbind()

    asyncio.run(main())
    assert [event["source_seq"] for event in pool.events()] == [1]
    with pytest.raises(AuditUnavailable):
        outbox.sink(_row())


def test_without_the_database_the_sink_fails_instead_of_dropping_the_row() -> None:
    pool = FakePool()
    pool.fail = True
    outbox = Outbox(lambda: pool)

    async def main() -> None:
        outbox.bind()
        try:
            with pytest.raises(ConnectionError):
                await asyncio.to_thread(outbox.sink, _row())
        finally:
            outbox.unbind()

    asyncio.run(main())


def test_delivery_sends_in_order_and_empties_the_outbox() -> None:
    pool, ingest = FakePool(), FakeIngest()
    outbox = Outbox(lambda: pool, ingest, idle_interval=0.01)
    assert outbox.delivers

    async def main() -> None:
        for _ in range(3):
            await outbox.record(_row())
        stop = asyncio.Event()
        task = asyncio.create_task(outbox.run(stop))
        for _ in range(500):
            if not pool.rows:
                break
            await asyncio.sleep(0.01)
        stop.set()
        await task

    asyncio.run(main())
    assert [line["source_seq"] for line in ingest.received] == [1, 2, 3]
    assert pool.rows == {}


def test_without_the_audit_client_folder_the_rows_wait_in_the_outbox() -> None:
    pool = FakePool()
    outbox = Outbox(lambda: pool)
    assert not outbox.delivers
    asyncio.run(outbox.record(_row()))
    with pytest.raises(RuntimeError, match="deliver"):
        asyncio.run(outbox.run(asyncio.Event()))
    assert len(pool.events()) == 1


# --- every query and every write of the service -------------------------------------


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}


def _query_caller(services: Services, issuer: FakeIssuer) -> tuple[Caller, str]:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-member"])
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/sources",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in _bearer(token).items()],
    }
    return services.access.check(Request(scope), _LIST), token


def _run_counted_actions(services: Services, issuer: FakeIssuer, author: str, member: str) -> str:
    """10 queries of a source, 2 writes and 2 refusals (DAT-25-A1); the token of the queries."""
    with TestClient(create_app(services), base_url=PUBLIC) as client:
        caller, query_token = _query_caller(services, issuer)
        for i in range(10):
            services.sources.call(caller, "paperless", "search_documents", {"query": f"{MARK} {i}"})
        for i in range(2):
            created = client.post(
                "/api/v1/datasets",
                json={"id": f"auftraege-{i}", **DATASET, "title": MARK},
                headers=_bearer(author),
            )
            assert created.status_code == 201
            refused = client.post(
                "/api/v1/datasets",
                json={"id": f"fremd-{i}", **DATASET, "title": MARK},
                headers=_bearer(member),
            )
            assert refused.status_code == 403
    return query_token


def test_every_query_and_every_write_leaves_exactly_one_row_without_content(
    issuer: FakeIssuer, clock: FakeClock, tmp_path: Path
) -> None:
    pool = FakePool()
    outbox = Outbox(lambda: pool)
    catalog_file = tmp_path / "services.json"
    # The store double hands the pool double's connection to the row of a write.
    store = MemoryStore(audit_connection=FakeConnection(pool))
    services = wire(_up(), issuer, trail=outbox, catalog_file=catalog_file, store=store)
    paperless = ToolServer(
        "mcp-paperless",
        services.sign_in.identity.keys,
        clock=clock,
        answer=lambda sub, tool, arguments: {"count": 7, "title": MARK},
    )
    serving = serve(paperless)
    address = next(serving)
    write_catalog(
        catalog_file,
        [
            entry("paperless", "mcp-paperless", address, [operation("search_documents")]),
            # The source of the datasets written below, with its declared class (DAT-24).
            entry("mcp.mssql", "mcp-mssql", address, [operation("query")], provider="mssql"),
        ],
    )
    services.sources.catalog.refresh()
    author = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-author"])
    member = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-member"])
    try:
        query_token = _run_counted_actions(services, issuer, author, member)
    finally:
        serving.close()
    events = pool.events()
    assert [event["source_seq"] for event in events] == list(range(1, 15))
    queries = [e for e in events if e["operation"] == "search_documents"]
    writes = [e for e in events if e["operation"] == "create_dataset"]
    assert len(queries) == 10
    assert {(e["role"], e["effect"], e["result"]) for e in queries} == {
        ("caller", "read", "allowed")
    }
    assert sorted(e["result"] for e in writes) == ["allowed", "allowed", "denied", "denied"]
    for event in events:
        validate_event(event)
        assert event["correlation_id"] == CORRELATION
    text = json.dumps(events)
    assert MARK not in text
    for token in (author, member, query_token):
        assert token not in text
    assert TOKEN_SHAPES.search(text) is None


class _BrokenAppend(CallbackTrail):
    """Takes rows of their own; a row inside the transaction of a write fails."""

    async def append(self, conn: Any, event: dict[str, Any]) -> None:
        raise ConnectionError("outbox unavailable")


def test_a_write_whose_row_cannot_be_written_does_not_happen(issuer: FakeIssuer) -> None:
    rows: list[dict[str, Any]] = []
    store = MemoryStore()
    services = wire(_up(), issuer, trail=_BrokenAppend(rows.append), store=store)
    author = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-author"])
    client = TestClient(create_app(services), base_url=PUBLIC)
    response = client.post(
        "/api/v1/datasets", json={"id": "auftraege", **DATASET}, headers=_bearer(author)
    )
    assert response.status_code == 500
    assert response.json()["code"] == "PK-INTERNAL-001"
    assert store.heads == {} and store.versions == {}
    (row,) = rows
    assert (row["operation"], row["result"], row["error_code"]) == (
        "create_dataset",
        "error",
        "PK-INTERNAL-001",
    )


def test_data_serves_no_route_that_reads_the_audit(issuer: FakeIssuer) -> None:
    # papaia-audit is the only store that can be read (kit contract audit.md).
    assert not [rule for rule in RULES if "audit" in rule.operation or "audit" in rule.path]
    services = wire(_up(), issuer, trail=CallbackTrail(lambda row: None))
    admin = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-admin"])
    client = TestClient(create_app(services), base_url=PUBLIC)
    for path in ("/api/v1/audit", "/api/v1/audit/export", "/audit", "/admin/audit"):
        assert client.get(path, headers=_bearer(admin)).status_code == 404
