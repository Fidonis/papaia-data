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
`papaia-audit` over mutual TLS with the audit client certificate the core
issues for the source `papaia-data` from the ingest CA of papaia-audit
(`AuditClientTransport`, folder `DATA_AUDIT_CLIENT_DIR`) and removes a row
only after it was acknowledged. papaia-audit takes no certificate of the
platform PKI. Without a usable certificate the rows wait in the outbox,
complete, and the service runs on. Data serves no route that reads the
audit: `papaia-audit` is the only store that can be read (kit contract
audit.md).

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
from pathlib import Path
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

import asyncpg
from papaia_kit.audit.transport import (
    AsyncIngestTransport,
    HttpsIngestTransport,
    IngestError,
)
from papaia_kit.audit.writer import AsyncAuditWriter, Backoff, DeliveryResult

from papaia_data.config import Settings

__all__ = [
    "AUDIT_CLIENT_FILES",
    "AUDIT_SOURCE",
    "CLIENT_MISSING",
    "CLIENT_UNUSABLE",
    "AuditClientTransport",
    "AuditUnavailable",
    "CallbackTrail",
    "Outbox",
    "Trail",
    "fixed_words",
    "log_trail",
    "statement",
    "transport_from_settings",
]

log = logging.getLogger("papaia_data.audit")

# The module's audit source at papaia-audit: the common name of the client
# certificate the core issues for it. papaia-audit takes the source from that
# certificate and stores a row only when the part of its writer before the
# first "/" is the same source; every row of Data names `papaia-data`.
AUDIT_SOURCE: Final = "papaia-data"
# The copy of the folder the core writes for the source
# (`infra/audit/clients/papaia-data`): the client certificate and key of the
# ingest CA, and that CA, against which the server is checked.
AUDIT_CLIENT_FILES: Final = ("ca.crt", "client.crt", "client.key")
# The detail of a delivery that cannot open TLS for want of these files
# (IngestError "tls"); the kit's writer logs it at every attempt.
CLIENT_MISSING: Final = "audit_client_missing"
CLIENT_UNUSABLE: Final = "audit_client_unusable"
# The state of a transport that has not looked at its folder yet.
_UNCHECKED: Final = "unchecked"

_TABLE: Final = re.compile(r"\baudit_outbox(?:_state)?\b")
_KIT_DELETE: Final = "DELETE FROM data.audit_outbox WHERE source_seq = $1"
_RELEASE: Final = "SELECT data.release_audit_row($1)"
# Longest wait of a worker thread for its row; the pool's command timeout is 30 s.
SINK_TIMEOUT: Final = 35.0


class AuditUnavailable(RuntimeError):  # noqa: N818 - the outcome, as AccessDenied
    """A row cannot be written now; the action it records must not go ahead."""


def fixed_words(words: Mapping[str, str]) -> dict[str, list[str]]:
    """The `detail` of a row that records fixed words, such as the outcome of a suggestion.

    The format has no field of its own for them and refuses an unknown one. They
    go into `objects`, the one list of names it knows, as `<name>.<word>`; the
    schema holds each to its character set. Never a text a person or a model wrote.
    """
    return {"objects": [f"{name}.{word}" for name, word in words.items()]}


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
    """Transport of an outbox without the audit client folder: nothing leaves."""

    async def send(self, body: bytes) -> bytes:
        del body
        raise IngestError("unreachable", "no audit client folder")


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

    async def deliver_once(self) -> DeliveryResult:
        """One batch to `papaia-audit`, as each turn of `run` sends it."""
        if not self.delivers:
            raise RuntimeError("no audit client folder: this outbox does not deliver")
        return await self._writer.deliver_once()

    async def run(self, stop: asyncio.Event) -> None:
        """Deliver until `stop` is set; one loop per service."""
        if not self.delivers:
            raise RuntimeError("no audit client folder: this outbox does not deliver")
        await self._writer.run(stop)


def _ingest_url(url: str) -> str:
    """The kit transport's rules for the address, checked when the transport is
    made, while the certificate may still be missing: https only, a host, no
    user information, no query or fragment."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ValueError("audit ingest requires an https URL; plaintext is refused")
    if not parts.hostname or parts.username or parts.password:
        raise ValueError("audit ingest URL needs a host and no user information")
    if parts.query or parts.fragment:
        raise ValueError("audit ingest URL must not carry a query or fragment")
    return url


def _stamp(path: Path) -> tuple[int, int, int]:
    """What changes when a file is replaced or rewritten."""
    found = path.stat()
    return found.st_ino, found.st_mtime_ns, found.st_size


class AuditClientTransport:
    """The transport to the ingest of papaia-audit with the audit client folder
    of the source `papaia-data` (`DATA_AUDIT_CLIENT_DIR`).

    The kit's transport makes the call: https only, the server checked against
    `ca.crt` of the folder (the core's ingest CA) with its host name,
    `client.crt` always presented. The files are read at the first delivery
    and again whenever one of them changes, so a certificate the core issues
    or replaces later is used as soon as data-audit-init has copied it, at the
    next start of the add-on, without restarting `data`. Without usable files
    a delivery fails with `IngestError` "tls" and the detail `CLIENT_MISSING`
    or `CLIENT_UNUSABLE`: the kit keeps the rows in the outbox and logs the
    reason at every attempt. Neither ever stops the service.
    """

    def __init__(self, directory: Path, url: str) -> None:
        self.directory = directory
        self.url = _ingest_url(url)
        self._loaded: tuple[tuple[int, int, int], ...] | None = None
        self._transport: HttpsIngestTransport | None = None
        self._reported: str | None = _UNCHECKED

    def _paths(self) -> list[Path]:
        return [self.directory / name for name in AUDIT_CLIENT_FILES]

    def _failed(self, detail: str) -> IngestError:
        self._loaded, self._transport = None, None
        self._report(detail)
        return IngestError("tls", detail)

    def _current(self) -> HttpsIngestTransport:
        ca, cert, key = self._paths()
        try:
            stamp = (_stamp(ca), _stamp(cert), _stamp(key))
        except OSError:
            raise self._failed(CLIENT_MISSING) from None
        if self._transport is None or stamp != self._loaded:
            try:
                self._transport = HttpsIngestTransport(
                    cert_file=cert, key_file=key, ca_file=ca, url=self.url
                )
            except ValueError:
                # The kit's message names no file content; this one names none either.
                raise self._failed(CLIENT_UNUSABLE) from None
            self._loaded = stamp
        self._report(None)
        return self._transport

    def _report(self, problem: str | None) -> None:
        """One line per change of the state, so the log of a long wait names
        the cause once and the kit's lines name it at every attempt."""
        if problem == self._reported:
            return
        self._reported = problem
        if problem is None:
            log.info("audit rows go to %s with the certificate in %s", self.url, self.directory)
        elif problem == CLIENT_MISSING:
            missing = [path.name for path in self._paths() if not path.is_file()]
            log.warning(
                "audit client certificate of %s missing (%s in %s): the audit rows wait in"
                " the outbox until the core issues it",
                AUDIT_SOURCE,
                ", ".join(missing) or "folder unreadable",
                self.directory,
            )
        else:
            log.warning(
                "audit client certificate of %s in %s cannot be loaded: the audit rows wait"
                " in the outbox",
                AUDIT_SOURCE,
                self.directory,
            )

    def check(self) -> str | None:
        """Read the folder now: None when the certificate can be used, else the
        detail a delivery would fail with."""
        try:
            self._current()
        except IngestError as error:
            return error.detail
        return None

    def send_now(self, body: bytes) -> bytes:
        """One batch, blocking; the files are read again when one changed."""
        return self._current().send(body)

    async def send(self, body: bytes) -> bytes:
        return await asyncio.to_thread(self.send_now, body)


def transport_from_settings(settings: Settings) -> AuditClientTransport | None:
    """The way to `papaia-audit`, or None while no audit client folder is set.

    The folder is read now, so the log names missing files at the start, not
    only once a row waits. Missing or unusable files never stop the start: the
    rows wait in the outbox until the core issues the certificate. ValueError
    only for an address the transport refuses, a mistake of the setup that
    does not heal.
    """
    if settings.audit_client_dir is None:
        return None
    transport = AuditClientTransport(Path(settings.audit_client_dir), settings.audit_url)
    transport.check()
    return transport
