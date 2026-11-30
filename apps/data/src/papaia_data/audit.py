"""Audit of Data through the kit's writer into the outbox of `data-db` (DAT-25, PLT-19; ADR 0024).

Every `papaia.audit/1` row of the service, for each query of a source, each
write, each status change and each refusal, goes through the kit's
`AsyncAuditWriter` into `data.audit_outbox` (migration 0007). The writer
checks the row against the format before anything is stored, so a row with
content or a token is refused instead of written.

- `append(conn, row)` writes in the caller's open transaction, next to the
  effect it records: both commit or neither (definition writes, review).
- `record(row)` writes in a transaction of its own, for a row without an
  effect in the database: a refusal, a query of a source, a write that
  did not happen.
- `sink(row)` is `record` for code that runs in a worker thread (the kit's
  check chain, the source gateway): it waits until the row is committed on
  the service's event loop and fails, never drops, when it cannot be written.

One delivery loop (`run`) sends the outbox in `source_seq` order to
`papaia-audit` over mutual TLS with the client certificate of the platform
PKI and removes a row only after it was acknowledged. Without a certificate
the rows wait in the outbox, complete, until one is configured. Data serves
no route that reads the audit: `papaia-audit` is the only store that can be
read (kit contract audit.md).

The kit's statements are written for DB-API drivers (`%s`, unqualified table
names); `statement` turns them into asyncpg's numbered parameters on the
tables of the schema `data`. The text stays the kit's, except for the removal
of a delivered row: the service role has no right to delete from the outbox
and calls the release function instead (`papaia_data.db.roles`). Values
always travel as parameters.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import asynccontextmanager
from typing import Any, Final, Protocol

import asyncpg
from papaia_kit.audit.transport import (
    AsyncIngestTransport,
    HttpsIngestTransport,
    IngestError,
    ThreadedIngestTransport,
)
from papaia_kit.audit.writer import AsyncAuditWriter, Backoff

from papaia_data.config import Settings

__all__ = [
    "AuditUnavailable",
    "CallbackTrail",
    "Outbox",
    "Trail",
    "log_trail",
    "statement",
    "transport_from_settings",
]

log = logging.getLogger("papaia_data.audit")

_TABLE: Final = re.compile(r"\baudit_outbox(?:_state)?\b")
_KIT_DELETE: Final = "DELETE FROM data.audit_outbox WHERE source_seq = $1"
_RELEASE: Final = "SELECT data.release_audit_row($1)"
# Longest wait of a worker thread for its row; the pool's command timeout is 30 s.
SINK_TIMEOUT: Final = 35.0


class AuditUnavailable(RuntimeError):  # noqa: N818 - the outcome, as AccessDenied
    """A row cannot be written now; the action it records must not go ahead."""


def statement(sql: str) -> str:
    """A statement of the kit's outbox on the tables of the schema `data`, numbered for asyncpg.

    The service role may not delete from the outbox: the kit's removal of an
    acknowledged row becomes a call of `data.release_audit_row`, which
    removes that row only while it is the front row (migration 0007).
    """
    counter = itertools.count(1)
    qualified = _TABLE.sub(lambda m: f"data.{m.group(0)}", sql)
    numbered = re.sub(r"%s", lambda _: f"${next(counter)}", qualified)
    return _RELEASE if numbered == _KIT_DELETE else numbered


class _Rows:
    def __init__(self, rows: Sequence[Any]) -> None:
        self._rows = [tuple(row) for row in rows]

    async def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _Connection:
    """The kit's `AsyncConnection` on an asyncpg connection.

    Inside the caller's transaction `commit` does nothing: the caller commits
    the effect and the row together. Outside one, every statement commits on
    its own, which is what the delivery needs.
    """

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def execute(self, sql: str, params: Sequence[Any] = (), /) -> _Rows:
        return _Rows(await self._conn.fetch(statement(sql), *params))

    async def commit(self) -> None:
        return None


class _NoDelivery:
    """Transport of an outbox without a client certificate: nothing leaves."""

    async def send(self, body: bytes) -> bytes:
        del body
        raise IngestError("unreachable", "no client certificate")


class Trail(Protocol):
    """Where the rows of the service go; `Outbox` in the service."""

    def sink(self, event: dict[str, Any]) -> None: ...
    async def record(self, event: Mapping[str, Any]) -> None: ...
    async def append(self, conn: Any, event: Mapping[str, Any]) -> None: ...


class CallbackTrail:
    """Hands every row to one callable; for checks without a database."""

    def __init__(self, callback: Callable[[dict[str, Any]], None]) -> None:
        self._callback = callback

    def sink(self, event: dict[str, Any]) -> None:
        self._callback(dict(event))

    async def record(self, event: Mapping[str, Any]) -> None:
        self._callback(dict(event))

    async def append(self, conn: Any, event: Mapping[str, Any]) -> None:
        del conn
        self._callback(dict(event))


def _log_row(row: dict[str, Any]) -> None:
    log.warning("%s", json.dumps(row, sort_keys=True, separators=(",", ":")))


def log_trail() -> CallbackTrail:
    """One JSON line per row on the log `papaia_data.audit`; for library use without a database."""
    return CallbackTrail(_log_row)


class Outbox:
    """The kit's writer on `data-db`; delivers when built with a transport."""

    def __init__(
        self,
        pool: Callable[[], asyncpg.Pool],
        transport: AsyncIngestTransport | None = None,
        *,
        backoff: Backoff | None = None,
        idle_interval: float = 1.0,
        sink_timeout: float = SINK_TIMEOUT,
    ) -> None:
        """`pool` returns the open pool of the store; it is asked on every use."""
        self.delivers = transport is not None
        self._pool = pool
        self._sink_timeout = sink_timeout
        self._loop: asyncio.AbstractEventLoop | None = None
        self._writer = AsyncAuditWriter(
            self._connect,
            transport or _NoDelivery(),
            dialect="postgres",
            backoff=backoff,
            idle_interval=idle_interval,
        )

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[_Connection]:
        async with self._pool().acquire() as conn:
            yield _Connection(conn)

    def bind(self) -> None:
        """Take the running event loop for `sink`; called when the application starts."""
        self._loop = asyncio.get_running_loop()

    def unbind(self) -> None:
        self._loop = None

    async def append(self, conn: Any, event: Mapping[str, Any]) -> None:
        """One row in the open transaction of `conn`; an invalid row raises before writing."""
        await self._writer.write(_Connection(conn), event)

    async def record(self, event: Mapping[str, Any]) -> None:
        """One row in a transaction of its own, committed when this returns."""
        async with self._pool().acquire() as conn, conn.transaction():
            await self.append(conn, event)

    def sink(self, event: dict[str, Any]) -> None:
        """`record` from a worker thread: returns when the row is committed, raises otherwise."""
        loop = self._loop
        if loop is None or loop.is_closed():
            raise AuditUnavailable("the audit outbox is not open")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            # Waiting here would block the loop that has to write the row.
            raise RuntimeError("audit sink called on the event loop; await record() instead")
        future = asyncio.run_coroutine_threadsafe(self.record(event), loop)
        try:
            future.result(timeout=self._sink_timeout)
        except FutureTimeout:
            future.cancel()
            raise AuditUnavailable("the audit row was not written in time") from None

    async def depth(self) -> int:
        """Rows waiting for delivery (`papaia_audit_outbox_depth`)."""
        return (await self._writer.status()).depth

    async def run(self, stop: asyncio.Event) -> None:
        """Deliver until `stop` is set; one loop per service."""
        if not self.delivers:
            raise RuntimeError("no client certificate: this outbox does not deliver")
        await self._writer.run(stop)


def transport_from_settings(settings: Settings) -> AsyncIngestTransport | None:
    """The way to `papaia-audit`, or None while no client certificate is configured.

    ValueError when the files cannot be loaded; the message names no content.
    """
    if settings.audit_files is None:
        return None
    cert_file, key_file, ca_file = settings.audit_files
    transport = HttpsIngestTransport(
        cert_file=cert_file, key_file=key_file, ca_file=ca_file, url=settings.audit_url
    )
    return ThreadedIngestTransport(transport)
