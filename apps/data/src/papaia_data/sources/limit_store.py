"""Storage of the protection settings in `data-db` (table `data.source_protection`).

One row per catalog id: the limits, the lock (time, reason, person) and the
last change. No address, no credential of a source (DAT-06-A6). The settings
are read once at start; a change is stored before it is applied, so a change
that could not be stored never takes effect.
"""

from __future__ import annotations

from typing import Protocol

import asyncpg

from papaia_data.definitions.store import PostgresStore
from papaia_data.sources.protection import Limits, SourceLock, SourceSetting

__all__ = ["LimitStore", "PostgresLimitStore"]

_LOAD = (
    "SELECT catalog_id, max_rows, timeout_s, concurrent, locked_at, lock_reason, locked_by,"
    " changed_by, changed_at FROM data.source_protection"
)
_SAVE = (
    "INSERT INTO data.source_protection (catalog_id, max_rows, timeout_s, concurrent,"
    " locked_at, lock_reason, locked_by, changed_by, changed_at)"
    " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)"
    " ON CONFLICT (catalog_id) DO UPDATE SET max_rows = EXCLUDED.max_rows,"
    " timeout_s = EXCLUDED.timeout_s, concurrent = EXCLUDED.concurrent,"
    " locked_at = EXCLUDED.locked_at, lock_reason = EXCLUDED.lock_reason,"
    " locked_by = EXCLUDED.locked_by, changed_by = EXCLUDED.changed_by,"
    " changed_at = EXCLUDED.changed_at"
)


class LimitStore(Protocol):
    """What the protection needs from a storage."""

    async def load(self) -> dict[str, SourceSetting]: ...
    async def save(self, entry_id: str, setting: SourceSetting) -> None: ...


def _setting(row: asyncpg.Record) -> SourceSetting:
    lock = (
        None
        if row["locked_at"] is None
        else SourceLock(since=row["locked_at"], reason=row["lock_reason"], by=row["locked_by"])
    )
    return SourceSetting(
        limits=Limits(row["max_rows"], row["timeout_s"], row["concurrent"]),
        lock=lock,
        changed_by=row["changed_by"],
        changed_at=row["changed_at"],
    )


class PostgresLimitStore:
    """The settings on `data-db`, through the pool of the definition store."""

    def __init__(self, store: PostgresStore) -> None:
        self._store = store

    async def load(self) -> dict[str, SourceSetting]:
        rows = await self._store.pool.fetch(_LOAD)
        return {row["catalog_id"]: _setting(row) for row in rows}

    async def save(self, entry_id: str, setting: SourceSetting) -> None:
        if setting.changed_by is None or setting.changed_at is None:
            raise ValueError("a stored setting names who changed it and when")
        lock = setting.lock
        await self._store.pool.execute(
            _SAVE,
            entry_id,
            setting.limits.max_rows,
            setting.limits.timeout_s,
            setting.limits.concurrent,
            None if lock is None else lock.since,
            None if lock is None else lock.reason,
            None if lock is None else lock.by,
            setting.changed_by,
            setting.changed_at,
        )
