"""The outbox of the audit on a real PostgreSQL (marker `db`, `make test-db`).

The kit's writer runs with the database role the service works with,
`data_service`: neither superuser nor owner of a table, member of no role.
The owner of the schema (`DATA_DB_USER`, the superuser of `data-db`) only
applies the migrations at start. With the service role a row cannot be
changed or deleted, the table cannot be emptied, the counter cannot be set
back and none of the triggers can be switched off or bypassed; a delivered
row leaves through the release function, front row only (DAT-25-A3,
PLT-19-A6). A write and its row commit together or not at all. The tests
drop and recreate the schema `data`: never point `DATA_TEST_DATABASE_URL` at
a database that matters.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import unquote, urlsplit

import asyncpg
import pytest
from audit_double import FakeIngest
from definitions_double import DATASET, body

from papaia_data.audit import Outbox
from papaia_data.config import Settings
from papaia_data.db.roles import SERVICE_ROLE, ServiceRoleError
from papaia_data.definitions.model import Version
from papaia_data.definitions.store import NewVersion, PostgresStore

pytestmark = pytest.mark.db

DSN_VARIABLE = "DATA_TEST_DATABASE_URL"
CORRELATION = "0b9e8d7c-6a5b-4c3d-9e2f-1a0b9c8d7e6f"
REFUSED = asyncpg.exceptions.RestrictViolationError
NOT_ALLOWED = asyncpg.exceptions.InsufficientPrivilegeError


def _settings() -> Settings:
    dsn = os.environ.get(DSN_VARIABLE)
    if not dsn:
        pytest.fail(f"{DSN_VARIABLE} is not set; run the database tests with `make test-db`")
    parts = urlsplit(dsn)
    return Settings(
        db_host=parts.hostname or "",
        db_port=parts.port or 5432,
        db_name=parts.path.lstrip("/"),
        db_user=unquote(parts.username or ""),
        db_password=unquote(parts.password or ""),
        db_service_password=secrets.token_hex(16),
        identity_url="https://id.example.test/realms/papaia",
        public_url="https://data.example.test",
    )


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


async def _owner(settings: Settings) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password,
        database=settings.db_name,
    )


Scenario = Callable[[PostgresStore, Outbox, asyncpg.Connection], Awaitable[None]]


def _run(scenario: Scenario, **options: Any) -> None:
    """`scenario` gets the open store (service role), its outbox and an owner connection."""
    settings = _settings()

    async def main() -> None:
        owner = await _owner(settings)
        try:
            await owner.execute("DROP SCHEMA IF EXISTS data CASCADE")
            store = PostgresStore(settings)
            await store.open()
            try:
                await scenario(store, Outbox(lambda: store.pool, **options), owner)
            finally:
                await store.close()
        finally:
            await owner.close()

    asyncio.run(main())


async def _front(pool: Any) -> list[int]:
    rows = await pool.fetch("SELECT source_seq FROM data.audit_outbox ORDER BY source_seq")
    return [row["source_seq"] for row in rows]


def test_the_service_works_as_a_role_without_rights_on_the_schema() -> None:
    async def scenario(store: PostgresStore, outbox: Outbox, owner: Any) -> None:
        del outbox
        pool = store.pool
        assert await pool.fetchval("SELECT current_user") == SERVICE_ROLE
        role = await pool.fetchrow(
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls"
            " FROM pg_roles WHERE rolname = current_user"
        )
        assert not any(role.values())
        owned = await pool.fetchval(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'data' AND pg_get_userbyid(c.relowner) = current_user"
        )
        assert owned == 0
        member_of = await pool.fetchval(
            "SELECT count(*) FROM pg_auth_members WHERE member = 'data_service'::regrole"
        )
        assert member_of == 0
        assert await owner.fetchval("SELECT current_user") != SERVICE_ROLE

    _run(scenario)


def test_rows_cannot_be_changed_deleted_or_emptied_with_the_service_role() -> None:
    async def scenario(store: PostgresStore, outbox: Outbox, owner: Any) -> None:
        del owner
        for _ in range(3):
            await outbox.record(_row())
        pool = store.pool
        with pytest.raises(NOT_ALLOWED):
            await pool.execute("UPDATE data.audit_outbox SET body = '{}' WHERE source_seq = 2")
        for statement in (
            "DELETE FROM data.audit_outbox WHERE source_seq = 1",
            "DELETE FROM data.audit_outbox WHERE source_seq = 3",
            "DELETE FROM data.audit_outbox",
            "TRUNCATE data.audit_outbox",
            "DELETE FROM data.audit_outbox_state",
            "TRUNCATE data.audit_outbox_state",
            "INSERT INTO data.audit_outbox_state (id, last_source_seq) VALUES (2, 0)",
        ):
            with pytest.raises(NOT_ALLOWED):
                await pool.execute(statement)
        with pytest.raises(REFUSED, match="counts up"):
            await pool.execute("UPDATE data.audit_outbox_state SET last_source_seq = 0")
        assert await _front(pool) == [1, 2, 3]

    _run(scenario)


def test_the_triggers_cannot_be_bypassed_with_the_service_role() -> None:
    """The bypasses an owner or superuser has are closed to the service role."""

    async def scenario(store: PostgresStore, outbox: Outbox, owner: Any) -> None:
        del owner
        for _ in range(3):
            await outbox.record(_row())
        async with store.pool.acquire() as conn:
            for statement in (
                "SET session_replication_role = replica",
                "ALTER TABLE data.audit_outbox DISABLE TRIGGER audit_outbox_kept",
                "ALTER TABLE data.audit_outbox DISABLE TRIGGER ALL",
                "DROP TRIGGER audit_outbox_kept ON data.audit_outbox",
                "DROP TRIGGER audit_outbox_state_kept ON data.audit_outbox_state",
                "DROP TABLE data.audit_outbox",
                "ALTER TABLE data.audit_outbox RENAME TO gone",
                "CREATE OR REPLACE FUNCTION data.keep_audit_outbox() RETURNS trigger"
                " LANGUAGE plpgsql AS $$ BEGIN RETURN OLD; END $$",
                "SET ROLE data",
                "ALTER ROLE data_service SUPERUSER",
            ):
                with pytest.raises(asyncpg.PostgresError) as refused:
                    await conn.execute(statement)
                assert refused.value.sqlstate in ("42501", "22023"), statement
            assert await conn.fetchval("SHOW session_replication_role") == "origin"
        assert await _front(store.pool) == [1, 2, 3]

    _run(scenario)


def test_rows_leave_only_from_the_front_through_the_release_function() -> None:
    async def scenario(store: PostgresStore, outbox: Outbox, owner: Any) -> None:
        del owner
        for _ in range(3):
            await outbox.record(_row())
        pool = store.pool
        with pytest.raises(REFUSED, match="in order"):
            await pool.execute("SELECT data.release_audit_row(2)")
        with pytest.raises(REFUSED, match="in order"):
            await pool.execute("SELECT data.release_audit_row(3)")
        await pool.execute("SELECT data.release_audit_row(1)")
        assert await _front(pool) == [2, 3]
        # Nothing behind the front, nothing that is not there.
        await pool.execute("SELECT data.release_audit_row(99)")
        assert await _front(pool) == [2, 3]

    _run(scenario)


def test_one_statement_removes_at_most_one_row_even_for_the_owner() -> None:
    """Defence in depth for the owner path: a bulk delete is refused as a whole."""

    async def scenario(store: PostgresStore, outbox: Outbox, owner: Any) -> None:
        for _ in range(3):
            await outbox.record(_row())
        with pytest.raises(REFUSED, match="one row"):
            await owner.execute("DELETE FROM data.audit_outbox")
        with pytest.raises(REFUSED, match="one row"):
            await owner.execute("DELETE FROM data.audit_outbox WHERE source_seq <= 2")
        with pytest.raises(REFUSED, match="never changed"):
            await owner.execute("UPDATE data.audit_outbox SET body = '{}' WHERE source_seq = 2")
        with pytest.raises(REFUSED, match="never emptied"):
            await owner.execute("TRUNCATE data.audit_outbox")
        assert await _front(store.pool) == [1, 2, 3]

    _run(scenario)


def test_each_start_takes_extra_rights_from_the_service_role_again() -> None:
    settings = _settings()

    async def main() -> None:
        owner = await _owner(settings)
        try:
            await owner.execute("DROP SCHEMA IF EXISTS data CASCADE")
            store = PostgresStore(settings)
            await store.open()
            await store.close()
            await owner.execute(
                f"ALTER ROLE {SERVICE_ROLE} SUPERUSER CREATEROLE CREATEDB BYPASSRLS"
            )
            await store.open()
            try:
                assert not await store.pool.fetchval(
                    "SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls"
                    " FROM pg_roles WHERE rolname = current_user"
                )
            finally:
                await store.close()
            # A membership in another role is not taken away silently: no start.
            await owner.execute(f"GRANT {settings.db_user} TO {SERVICE_ROLE}")
            try:
                with pytest.raises(ServiceRoleError, match="member"):
                    await store.open()
            finally:
                await owner.execute(f"REVOKE {settings.db_user} FROM {SERVICE_ROLE}")
                await store.close()
        finally:
            await owner.execute(f"ALTER ROLE {SERVICE_ROLE} NOSUPERUSER")
            await owner.close()

    asyncio.run(main())


def test_delivery_removes_acknowledged_rows_in_order() -> None:
    ingest = FakeIngest()

    async def scenario(store: PostgresStore, outbox: Outbox, owner: Any) -> None:
        del owner
        for _ in range(3):
            await outbox.record(_row())
        stop = asyncio.Event()
        task = asyncio.create_task(outbox.run(stop))
        for _ in range(500):
            if not await store.pool.fetchval("SELECT count(*) FROM data.audit_outbox"):
                break
            await asyncio.sleep(0.01)
        stop.set()
        await task
        assert await store.pool.fetchval("SELECT count(*) FROM data.audit_outbox") == 0
        # The counter goes on: a later row is never numbered like a delivered one.
        await outbox.record(_row())
        assert await store.pool.fetchval("SELECT source_seq FROM data.audit_outbox") == 4

    _run(scenario, transport=ingest, idle_interval=0.01)
    assert [line["source_seq"] for line in ingest.received] == [1, 2, 3]


def test_a_write_and_its_row_commit_together() -> None:
    async def scenario(store: PostgresStore, outbox: Outbox, owner: Any) -> None:
        del owner
        new = NewVersion(body(DATASET), "internal", "anna")

        async def broken(conn: Any, version: Version) -> None:
            await outbox.append(conn, _row(object_ref={"type": "dataset", "id": "x"}))
            raise ConnectionError("row lost")

        with pytest.raises(ConnectionError):
            await store.create("dataset", "auftraege", new, audit=broken)
        assert await store.history("dataset", "auftraege") == []
        assert await store.pool.fetchval("SELECT count(*) FROM data.audit_outbox") == 0

        async def finish(conn: Any, version: Version) -> None:
            ref = {"type": "dataset", "id": f"{version.id}@{version.version}"}
            await outbox.append(conn, _row(object_ref=ref))

        await store.create("dataset", "auftraege", new, audit=finish)
        rows = await store.pool.fetch("SELECT source_seq FROM data.audit_outbox")
        # The rolled back row gave its number back: the counter has no gap.
        assert [row["source_seq"] for row in rows] == [1]

    _run(scenario)
