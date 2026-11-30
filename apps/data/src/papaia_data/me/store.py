"""What the personal-area module API keeps in `data-db` (migration 0004).

- `data.me_settings`: the values of a settings group per person, with a
  version that makes the ETag; a write names the version it started from and
  a stale one is refused (`Stale`, 412).
- `data.me_requests`: the answer of every write per person, method, path and
  idempotency key with the SHA-256 of the body, kept 48 hours. The answer is
  stored in the transaction of the write, so a repeat gets exactly the first
  answer and nothing runs twice.
- `data.projects`: the person's projects with their question texts; the
  person deletes them here (`erase_projects`), after the erasure journal.
- `data.erasure_applied`: the last `seq` of the erasure journal, stored with
  the deletion; it only rises. After a restore `reapply_erase` deletes a
  journalled project again and raises it in the same transaction
  (`papaia_data.erasure`).

Definitions are read only: one's own (`responsible_sub`) and whether another
version builds on them (`data.definition_refs`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Protocol

import asyncpg

from papaia_data.definitions.store import PostgresStore
from papaia_data.me.journal import JOURNAL_MODULE

__all__ = [
    "Answer",
    "Attempt",
    "Counts",
    "GroupState",
    "JournalProjects",
    "KeyInUse",
    "KeyReused",
    "MeStore",
    "OwnDefinition",
    "PostgresMeStore",
    "Project",
    "Stale",
]

# At least the 24 hours of the contract.
_KEEP_REQUESTS: Final = timedelta(hours=48)


@dataclass(frozen=True)
class Attempt:
    """One write: the person, the route and the idempotency key, and the SHA-256 of its body."""

    sub: str
    method: str
    path: str
    key: str
    fingerprint: str


@dataclass(frozen=True)
class Answer:
    """Status and body of a write, as answered first and repeated."""

    status: int
    body: dict[str, Any]


class KeyReused(Exception):  # noqa: N818 - answered as 409 conflict
    """The key was used for another body on this route."""


class KeyInUse(Exception):  # noqa: N818 - the caller reads the stored answer again
    """A concurrent request stored an answer under the key first."""


class Stale(Exception):  # noqa: N818 - answered as 412 stale
    def __init__(self, version: int) -> None:
        super().__init__(f"current version {version}")
        self.version = version


@dataclass(frozen=True)
class GroupState:
    version: int
    values: dict[str, Any]


@dataclass(frozen=True)
class Counts:
    projects: int
    definitions: int
    used_definitions: int


@dataclass(frozen=True)
class Project:
    id: str
    title: str
    step: str
    state: str
    question_text: str
    created_at: datetime
    updated_at: datetime
    # The metric step 3 opens with after a metric request ended (d&a 1.10).
    preselected_metric: str | None = None
    # The choices of the guided dialog and the analysis it saved (migration 0010).
    selection: dict[str, Any] = field(default_factory=dict)
    analysis_id: str | None = None
    analysis_version: int | None = None


@dataclass(frozen=True)
class OwnDefinition:
    """The latest version of a definition the person is responsible for."""

    kind: str
    id: str
    latest_version: int
    status: str
    data_class: str
    created_at: datetime
    content: dict[str, Any]
    used: bool


# Writes the journal entries of the projects about to be deleted; the `seq` of
# the last entry, or None without a journal. Raises when it cannot write.
type JournalProjects = Callable[[Sequence[str]], Awaitable[int | None]]


class MeStore(Protocol):
    async def remembered(self, attempt: Attempt) -> Answer | None: ...
    async def group(self, sub: str, group: str) -> GroupState: ...
    async def replace_group(
        self,
        attempt: Attempt,
        group: str,
        base_version: int,
        values: dict[str, Any],
        answer: Callable[[int], Answer],
    ) -> Answer: ...
    async def erase_projects(
        self, attempt: Attempt, journal: JournalProjects, answer: Callable[[int], Answer]
    ) -> Answer: ...
    async def counts(self, sub: str) -> Counts: ...
    async def projects(self, sub: str) -> list[Project]: ...
    async def own_definitions(self, sub: str) -> list[OwnDefinition]: ...
    async def erasure_seq(self) -> int: ...
    async def reapply_erase(self, seq: int, project_id: str) -> int: ...


# The applied seq of the erasure journal only rises: two deletions may commit
# in either order, and a replay never lowers it.
_RAISE_APPLIED = (
    "INSERT INTO data.erasure_applied (module, seq) VALUES ($1, $2)"
    " ON CONFLICT (module) DO UPDATE"
    " SET seq = greatest(data.erasure_applied.seq, EXCLUDED.seq),"
    " applied_at = now()"
)

# Own definitions with their latest version; `used` when any version of
# another definition refers to any version of it.
_OWN_DEFINITIONS = (
    "SELECT v.kind, v.id, v.version, v.status, v.data_class, v.created_at, v.content,"
    " EXISTS (SELECT 1 FROM data.definition_refs r"
    "   WHERE r.ref_kind = d.kind AND r.ref_id = d.id) AS used"
    " FROM data.definitions d"
    " JOIN data.definition_versions v"
    "   ON v.kind = d.kind AND v.id = d.id AND v.version = d.latest_version"
    " WHERE d.responsible_sub = $1 ORDER BY v.kind, v.id"
)
_OWN_PROJECTS = (
    "SELECT id, title, step, state, question_text, created_at, updated_at, preselected_metric"
    " FROM data.projects WHERE owner_sub = $1 ORDER BY id"
)


class PostgresMeStore:
    """The store on `data-db`; uses the pool of the definition store (opened with it)."""

    def __init__(self, definitions: PostgresStore) -> None:
        self._definitions = definitions

    @property
    def _pool(self) -> asyncpg.Pool:
        return self._definitions.pool

    async def remembered(self, attempt: Attempt) -> Answer | None:
        row = await self._pool.fetchrow(
            "SELECT fingerprint, status, answer FROM data.me_requests"
            " WHERE sub = $1 AND method = $2 AND path = $3 AND key = $4"
            " AND created_at > now() - $5::interval",
            attempt.sub,
            attempt.method,
            attempt.path,
            attempt.key,
            _KEEP_REQUESTS,
        )
        if row is None:
            return None
        if row["fingerprint"] != attempt.fingerprint:
            raise KeyReused(attempt.key)
        return Answer(row["status"], row["answer"])

    async def _remember(self, conn: asyncpg.Connection, attempt: Attempt, answer: Answer) -> None:
        await conn.execute(
            "DELETE FROM data.me_requests WHERE created_at <= now() - $1::interval",
            _KEEP_REQUESTS,
        )
        try:
            await conn.execute(
                "INSERT INTO data.me_requests (sub, method, path, key, fingerprint, status, answer)"
                " VALUES ($1, $2, $3, $4, $5, $6, $7)",
                attempt.sub,
                attempt.method,
                attempt.path,
                attempt.key,
                attempt.fingerprint,
                answer.status,
                answer.body,
            )
        except asyncpg.UniqueViolationError:
            raise KeyInUse(attempt.key) from None

    async def group(self, sub: str, group: str) -> GroupState:
        row = await self._pool.fetchrow(
            "SELECT version, content FROM data.me_settings WHERE sub = $1 AND group_id = $2",
            sub,
            group,
        )
        return GroupState(0, {}) if row is None else GroupState(row["version"], row["content"])

    async def replace_group(
        self,
        attempt: Attempt,
        group: str,
        base_version: int,
        values: dict[str, Any],
        answer: Callable[[int], Answer],
    ) -> Answer:
        async with self._pool.acquire() as conn, conn.transaction():
            current = await conn.fetchval(
                "SELECT version FROM data.me_settings WHERE sub = $1 AND group_id = $2 FOR UPDATE",
                attempt.sub,
                group,
            )
            if (current or 0) != base_version:
                raise Stale(current or 0)
            number = base_version + 1
            result = answer(number)
            await self._remember(conn, attempt, result)
            try:
                await conn.execute(
                    "INSERT INTO data.me_settings (sub, group_id, version, content)"
                    " VALUES ($1, $2, $3, $4)"
                    " ON CONFLICT (sub, group_id) DO UPDATE"
                    " SET version = EXCLUDED.version, content = EXCLUDED.content,"
                    " updated_at = now()"
                    " WHERE data.me_settings.version = $5",
                    attempt.sub,
                    group,
                    number,
                    values,
                    base_version,
                )
            except asyncpg.UniqueViolationError:
                # A first write of the group by a concurrent request.
                raise Stale(number) from None
            return result

    async def erase_projects(
        self, attempt: Attempt, journal: JournalProjects, answer: Callable[[int], Answer]
    ) -> Answer:
        async with self._pool.acquire() as conn, conn.transaction():
            ids = [
                row["id"]
                for row in await conn.fetch(
                    "SELECT id FROM data.projects WHERE owner_sub = $1 ORDER BY id FOR UPDATE",
                    attempt.sub,
                )
            ]
            result = answer(len(ids))
            # The key first: a repeat that raced this request journals nothing.
            await self._remember(conn, attempt, result)
            seq = await journal(ids)
            if seq is not None:
                await conn.execute(_RAISE_APPLIED, JOURNAL_MODULE, seq)
            await conn.execute("DELETE FROM data.projects WHERE id = ANY($1::text[])", ids)
            return result

    async def erasure_seq(self) -> int:
        seq = await self._pool.fetchval(
            "SELECT seq FROM data.erasure_applied WHERE module = $1", JOURNAL_MODULE
        )
        return int(seq or 0)

    async def reapply_erase(self, seq: int, project_id: str) -> int:
        """Delete the project again (gone already: nothing) and store `seq`; rows deleted."""
        async with self._pool.acquire() as conn, conn.transaction():
            deleted = await conn.fetch(
                "DELETE FROM data.projects WHERE id = $1 RETURNING id", project_id
            )
            await conn.execute(_RAISE_APPLIED, JOURNAL_MODULE, seq)
            return len(deleted)

    async def counts(self, sub: str) -> Counts:
        projects = await self._pool.fetchval(
            "SELECT count(*) FROM data.projects WHERE owner_sub = $1", sub
        )
        own = await self.own_definitions(sub)
        used = sum(1 for d in own if d.used)
        return Counts(projects=projects, definitions=len(own) - used, used_definitions=used)

    async def projects(self, sub: str) -> list[Project]:
        rows = await self._pool.fetch(_OWN_PROJECTS, sub)
        return [
            Project(
                id=row["id"],
                title=row["title"],
                step=row["step"],
                state=row["state"],
                question_text=row["question_text"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                preselected_metric=row["preselected_metric"],
            )
            for row in rows
        ]

    async def own_definitions(self, sub: str) -> list[OwnDefinition]:
        rows = await self._pool.fetch(_OWN_DEFINITIONS, sub)
        return [
            OwnDefinition(
                kind=row["kind"],
                id=row["id"],
                latest_version=row["version"],
                status=row["status"],
                data_class=row["data_class"],
                created_at=row["created_at"],
                content=row["content"],
                used=row["used"],
            )
            for row in rows
        ]
