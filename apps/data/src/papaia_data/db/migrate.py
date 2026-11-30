"""Forward-only migrations of `data-db` (d&a 1.3, DAT-32).

Files `migrations/NNNN_<name>.sql` are applied in order, all pending files in
one transaction under a transaction-level advisory lock, so two starting
services never apply the same file twice and a failing file leaves none
applied. `data.schema_migrations` keeps the name and the SHA-256 of every
applied file. A changed applied file, a gap in the numbering or an applied
migration this service does not ship (the database is newer than the image)
stops the start instead of running on a schema the code does not know. There
is no way back; a correction is a new file.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from importlib import resources
from typing import Final

import asyncpg

__all__ = ["Migration", "MigrationError", "apply", "shipped"]

# Advisory lock key of the migrations of Data: "papaia-d" as a 64-bit integer.
LOCK_KEY: Final = 0x7061706169612D64
_NAME = re.compile(r"(\d{4})_[a-z0-9_]{1,60}\.sql")
_BOOKKEEPING = (
    "CREATE SCHEMA IF NOT EXISTS data",
    "CREATE TABLE IF NOT EXISTS data.schema_migrations ("
    " name text PRIMARY KEY, sha256 text NOT NULL,"
    " applied_at timestamptz NOT NULL DEFAULT now())",
)


class MigrationError(RuntimeError):
    """The schema of `data-db` and the migrations of this service disagree."""


@dataclass(frozen=True)
class Migration:
    name: str
    sql: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def shipped() -> list[Migration]:
    """The migrations of this service, in order; numbered 0001 upwards without gaps."""
    folder = resources.files("papaia_data.db") / "migrations"
    found = sorted(
        (entry.name, entry.read_text(encoding="utf-8"))
        for entry in folder.iterdir()
        if entry.name.endswith(".sql")
    )
    result = []
    for position, (name, sql) in enumerate(found, start=1):
        match = _NAME.fullmatch(name)
        if match is None or int(match.group(1)) != position:
            raise MigrationError(f"migration file {name}: expected number {position:04d}")
        result.append(Migration(name, sql))
    return result


async def apply(conn: asyncpg.Connection, migrations: list[Migration] | None = None) -> list[str]:
    """Apply what is missing; returns the names applied now."""
    todo = shipped() if migrations is None else migrations
    known = {m.name: m for m in todo}
    done: list[str] = []
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", LOCK_KEY)
        for statement in _BOOKKEEPING:
            await conn.execute(statement)
        applied = {
            row["name"]: row["sha256"]
            for row in await conn.fetch("SELECT name, sha256 FROM data.schema_migrations")
        }
        unknown = sorted(set(applied) - set(known))
        if unknown:
            raise MigrationError(f"database has migrations this service does not ship: {unknown}")
        for migration in todo:
            if migration.name in applied:
                if applied[migration.name] != migration.sha256:
                    raise MigrationError(f"{migration.name}: changed after it was applied")
                continue
            await conn.execute(migration.sql)
            await conn.execute(
                "INSERT INTO data.schema_migrations (name, sha256) VALUES ($1, $2)",
                migration.name,
                migration.sha256,
            )
            done.append(migration.name)
    return done
