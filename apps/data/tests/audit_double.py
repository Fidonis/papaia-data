"""Doubles of the audit path: a pool that keeps the outbox of `data-db` in memory, and an ingest.

`FakePool` answers exactly the statements the kit's writer sends, after
`papaia_data.audit` turned them into numbered parameters on the tables of the
schema `data`; any other statement fails the test. A transaction keeps its
changes until it ends and drops them when it fails, as PostgreSQL does. The
tests marked `db` run the same writer against a real server.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

_NEXT = (
    "UPDATE data.audit_outbox_state SET last_source_seq = last_source_seq + 1"
    " WHERE id = 1 RETURNING last_source_seq"
)
_INSERT = "INSERT INTO data.audit_outbox (source_seq, created_at, body) VALUES ($1, $2, $3)"
_BATCH = "SELECT source_seq, body FROM data.audit_outbox ORDER BY source_seq LIMIT $1"
_DELETE = "SELECT data.release_audit_row($1)"
_STATUS = "SELECT COUNT(*), MIN(created_at) FROM data.audit_outbox"


class FakeConnection:
    def __init__(self, pool: FakePool) -> None:
        self._pool = pool

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        saved = (self._pool.last, dict(self._pool.rows))
        try:
            yield
        except BaseException:
            self._pool.last, self._pool.rows = saved[0], saved[1]
            raise

    async def fetch(self, sql: str, *params: Any) -> list[tuple[Any, ...]]:
        pool = self._pool
        pool.statements.append(sql)
        if pool.fail:
            raise ConnectionError("database unavailable")
        if sql == _NEXT:
            pool.last += 1
            return [(pool.last,)]
        if sql == _INSERT:
            source_seq, created_at, body = params
            pool.rows[source_seq] = (created_at, body)
            return []
        if sql == _BATCH:
            (limit,) = params
            return [(seq, pool.rows[seq][1]) for seq in sorted(pool.rows)[:limit]]
        if sql == _DELETE:
            (source_seq,) = params
            pool.rows.pop(source_seq, None)
            return []
        if sql == _STATUS:
            times = [created for created, _ in pool.rows.values()]
            return [(len(times), min(times) if times else None)]
        raise AssertionError(f"statement the outbox does not send: {sql}")


class FakePool:
    """The outbox tables of `data-db`: the counter row and the rows by `source_seq`."""

    def __init__(self) -> None:
        self.last = 0
        self.rows: dict[int, tuple[str, str]] = {}
        self.statements: list[str] = []
        self.fail = False

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[FakeConnection]:
        yield FakeConnection(self)

    def events(self) -> list[dict[str, Any]]:
        """The rows waiting for delivery, in `source_seq` order."""
        return [json.loads(self.rows[seq][1]) for seq in sorted(self.rows)]


class FakeIngest:
    """papaia-audit's ingest: acknowledges every line and keeps what it received."""

    def __init__(self) -> None:
        self.received: list[dict[str, Any]] = []

    async def send(self, body: bytes) -> bytes:
        lines = [json.loads(line) for line in body.decode("utf-8").splitlines()]
        self.received.extend(lines)
        seq = len(self.received) - len(lines)
        acknowledged = [
            {"source_seq": line["source_seq"], "seq": seq + i} for i, line in enumerate(lines, 1)
        ]
        return json.dumps({"acknowledged": acknowledged}).encode("utf-8")
