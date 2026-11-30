"""Storage of the definitions in `data-db` (schema `data`, migrations 0001 to 0004).

A version is written once and never changed afterwards except for its review
status; the database refuses anything else with a trigger, including a status
step that d&a 1.4 does not allow. A status change names the status the caller
saw; a version that moved on meanwhile is a `Conflict` (409). A new version is
only written on top of the latest one: the head row is locked, its latest
version compared with the version the author started from, and a stale base is
a `Conflict` (409) instead of a silent overwrite (DAT-02-A4). The primary key
(kind, id, version) refuses a second version with the same number even without
the lock.

A write takes an optional `audit`: it is awaited with the connection and the
written version as the last step inside the write's transaction, so the
write and its `papaia.audit/1` row in the outbox commit together or not at
all (kit contract audit.md, "Writer and ingest").

The same database keeps the handovers of analysis versions to Studio
(migration 0003): one row per analysis version, opened once with its object
and idempotency key, then settled with Studio's answer.

It also keeps the usages of metric versions in Studio dashboards (migration
0004, DAT-20): one row per app and metric, written only while the metric
version is not withdrawn, and a metric version is not withdrawn while a row
names it. Both checks hold the version row, so a usage and a withdrawal at the
same time cannot both go through.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

import asyncpg

from papaia_data.config import Settings
from papaia_data.db import migrate, roles
from papaia_data.definitions.model import (
    DRAFT,
    REVIEWED,
    WITHDRAWN,
    Content,
    Kind,
    Ref,
    Version,
)

__all__ = [
    "USAGE_STATES",
    "Conflict",
    "DashboardUsage",
    "Finish",
    "Handover",
    "InUse",
    "NewVersion",
    "PostgresStore",
    "StatusChange",
    "Store",
    "UnknownObject",
    "Usage",
    "Usages",
    "Withdrawn",
]

_REF_KIND: dict[Kind, Kind] = {"metric": "dataset", "analysis": "metric"}
_POOL_SIZE = 4
_COMMAND_TIMEOUT = 30.0

# Full statements, never assembled from parts.
_VERSION = (
    "SELECT v.kind, v.id, v.version, v.status, d.responsible_sub, v.created_by,"
    " v.created_at, v.data_class, v.content, v.reviewed_by, v.reviewed_at, v.self_review"
    " FROM data.definition_versions v JOIN data.definitions d ON d.kind = v.kind AND d.id = v.id"
    " WHERE v.kind = $1 AND v.id = $2 AND v.version = $3"
)
_HISTORY = (
    "SELECT v.kind, v.id, v.version, v.status, d.responsible_sub, v.created_by,"
    " v.created_at, v.data_class, v.content, v.reviewed_by, v.reviewed_at, v.self_review"
    " FROM data.definition_versions v JOIN data.definitions d ON d.kind = v.kind AND d.id = v.id"
    " WHERE v.kind = $1 AND v.id = $2 ORDER BY v.version"
)
_LATEST = (
    "SELECT v.kind, v.id, v.version, v.status, d.responsible_sub, v.created_by,"
    " v.created_at, v.data_class, v.content, v.reviewed_by, v.reviewed_at, v.self_review"
    " FROM data.definition_versions v JOIN data.definitions d ON d.kind = v.kind AND d.id = v.id"
    " WHERE v.kind = $1 AND v.version = d.latest_version"
    " AND ($2::text IS NULL OR d.responsible_sub = $2) ORDER BY v.id"
)


# Writes the audit row of a write in its transaction: (connection, written version).
Finish = Callable[[Any, Version], Awaitable[None]]


class Conflict(Exception):  # noqa: N818 - answered as 409
    """The id exists already, or the base version is not the latest one."""


class UnknownObject(Exception):  # noqa: N818 - answered as 404
    """No object of this kind with this id."""


class Withdrawn(Exception):  # noqa: N818 - answered as 409
    """The metric version is withdrawn; nothing may be bound to it."""


class InUse(Exception):  # noqa: N818 - answered as 409
    """The metric version is used in a dashboard; it is not withdrawn."""


# State of the analysis' project as Studio reports it (vorhaben.zustand, UXA-P04).
USAGE_STATES: Final = ("entwurf_in_studio", "wartet_auf_pruefung", "geteilt")


@dataclass(frozen=True)
class NewVersion:
    """What a caller hands over for a new version; number and time come from the store."""

    content: Content
    data_class: str
    created_by: str
    refs: tuple[Ref, ...] = ()


@dataclass(frozen=True)
class StatusChange:
    """One step of the review status of a version (d&a 1.4).

    `expected` is the status the caller decided on; `by` the acting person.
    With the step to "geprueft" `by` becomes the reviewer, and `self_review`
    marks a review by the creator while four eyes are off.
    """

    expected: str
    status: str
    by: str
    self_review: bool = False


@dataclass(frozen=True, order=True)
class Usage:
    """An analysis version that uses a metric version (DAT-02-A3)."""

    analysis_id: str
    analysis_version: int
    metric_version: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "analysis",
            "id": self.analysis_id,
            "version": self.analysis_version,
            "metric_version": self.metric_version,
        }


@dataclass(frozen=True)
class Usages:
    """The usages of a metric as one person may see them.

    `own` names the analysis versions of that person; analyses of anyone else
    are private to them and only counted (`others`, analysis versions).
    """

    own: list[Usage]
    others: int


@dataclass(frozen=True)
class DashboardUsage:
    """An app in Studio bound to one metric version (DAT-20-A3).

    `state` is one of `USAGE_STATES`; `None` when recording keeps the stored
    state (a new row starts as `entwurf_in_studio`).
    """

    app_id: str
    metric_id: str
    metric_version: int
    owner_sub: str
    title: str
    url: str
    state: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "title": self.title,
            "owner_sub": self.owner_sub,
            "url": self.url,
            "metric_version": self.metric_version,
            "state": self.state,
        }


@dataclass(frozen=True)
class Handover:
    """The handover of one analysis version and Studio's answer to it.

    `state`: `pending` (sent or about to be sent, no answer kept), `accepted`
    (Studio made the draft `draft_id` at `draft_url`) or `refused` (Studio's
    code in `studio_code`). `document` is the object as sent, a reference
    without data.
    """

    analysis_id: str
    analysis_version: int
    idempotency_key: str
    responsible_sub: str
    document: dict[str, Any]
    state: str = "pending"
    draft_id: str | None = None
    draft_url: str | None = None
    studio_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "analysis_version": self.analysis_version,
            "state": self.state,
            "draft_id": self.draft_id,
            "draft_url": self.draft_url,
            "studio_code": self.studio_code,
            "handover": self.document,
        }


class Store(Protocol):
    """What the API needs from the storage of the definitions."""

    async def open(self) -> None: ...
    async def close(self) -> None: ...
    async def create(
        self, kind: Kind, object_id: str, new: NewVersion, *, audit: Finish | None = None
    ) -> Version: ...
    async def add_version(
        self,
        kind: Kind,
        object_id: str,
        base_version: int,
        new: NewVersion,
        *,
        audit: Finish | None = None,
    ) -> Version: ...
    async def version(self, kind: Kind, object_id: str, version: int) -> Version | None: ...
    async def history(self, kind: Kind, object_id: str) -> list[Version]: ...
    async def latest(self, kind: Kind, *, responsible: str | None = None) -> list[Version]: ...
    async def usages(self, metric_id: str, *, responsible: str) -> Usages: ...
    async def set_status(
        self,
        kind: Kind,
        object_id: str,
        version: int,
        change: StatusChange,
        *,
        audit: Finish | None = None,
    ) -> Version: ...
    async def handover(self, analysis_id: str, version: int) -> Handover | None: ...
    async def handovers(self, analysis_id: str) -> list[Handover]: ...
    async def open_handover(self, new: Handover) -> Handover: ...
    async def settle_handover(
        self,
        analysis_id: str,
        version: int,
        state: str,
        *,
        draft_id: str | None,
        draft_url: str | None,
        studio_code: str | None,
    ) -> Handover: ...
    async def record_usage(self, usage: DashboardUsage) -> DashboardUsage: ...
    async def drop_usages(
        self, app_id: str, *, owner: str, metric_id: str | None = None
    ) -> int: ...
    async def dashboards(
        self, metric_id: str, version: int | None = None
    ) -> list[DashboardUsage]: ...


_HANDOVER = (
    "SELECT analysis_id, analysis_version, idempotency_key::text AS idempotency_key,"
    " responsible_sub, object, state, draft_id, draft_url, studio_code FROM data.handovers"
)


def _handover(row: asyncpg.Record) -> Handover:
    return Handover(
        analysis_id=row["analysis_id"],
        analysis_version=row["analysis_version"],
        idempotency_key=row["idempotency_key"],
        responsible_sub=row["responsible_sub"],
        document=row["object"],
        state=row["state"],
        draft_id=row["draft_id"],
        draft_url=row["draft_url"],
        studio_code=row["studio_code"],
    )


_USAGE = "SELECT app_id, metric_id, metric_version, owner_sub, title, url, state FROM data.usages"


def _usage(row: asyncpg.Record) -> DashboardUsage:
    return DashboardUsage(
        app_id=row["app_id"],
        metric_id=row["metric_id"],
        metric_version=row["metric_version"],
        owner_sub=row["owner_sub"],
        title=row["title"],
        url=row["url"],
        state=row["state"],
    )


def _row(row: asyncpg.Record) -> Version:
    return Version(
        kind=row["kind"],
        id=row["id"],
        version=row["version"],
        status=row["status"],
        responsible_sub=row["responsible_sub"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        data_class=row["data_class"],
        content=row["content"],
        reviewed_by=row["reviewed_by"],
        reviewed_at=row["reviewed_at"],
        self_review=row["self_review"],
    )


async def _json_codec(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb",
        encoder=lambda value: json.dumps(value, separators=(",", ":")),
        decoder=json.loads,
        schema="pg_catalog",
    )


class PostgresStore:
    """The store on `data-db`.

    `open` applies the migrations as the owner of the schema, resets the
    service role (`papaia_data.db.roles`) and closes that connection; the
    pool then works as the service role only (DAT-25-A3).
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool: asyncpg.Pool | None = None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("definition store is not open")
        return self._pool

    async def open(self) -> None:
        s = self._settings
        owner = await asyncpg.connect(
            host=s.db_host,
            port=s.db_port,
            user=s.db_user,
            password=s.db_password,
            database=s.db_name,
            command_timeout=_COMMAND_TIMEOUT,
            server_settings={"application_name": "papaia-data-migrate"},
        )
        try:
            await migrate.apply(owner)
            await roles.prepare(owner, s.db_service_password)
        finally:
            await owner.close()
        self._pool = await asyncpg.create_pool(
            host=s.db_host,
            port=s.db_port,
            user=roles.SERVICE_ROLE,
            password=s.db_service_password,
            database=s.db_name,
            min_size=1,
            max_size=_POOL_SIZE,
            command_timeout=_COMMAND_TIMEOUT,
            init=_json_codec,
            server_settings={"application_name": "papaia-data"},
        )

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def create(
        self, kind: Kind, object_id: str, new: NewVersion, *, audit: Finish | None = None
    ) -> Version:
        async with self.pool.acquire() as conn, conn.transaction():
            try:
                await conn.execute(
                    "INSERT INTO data.definitions (kind, id, responsible_sub, latest_version)"
                    " VALUES ($1, $2, $3, 1)",
                    kind,
                    object_id,
                    new.created_by,
                )
            except asyncpg.UniqueViolationError:
                raise Conflict(object_id) from None
            created = await self._insert(conn, (kind, object_id, 1), new, new.created_by)
            if audit is not None:
                await audit(conn, created)
            return created

    async def add_version(
        self,
        kind: Kind,
        object_id: str,
        base_version: int,
        new: NewVersion,
        *,
        audit: Finish | None = None,
    ) -> Version:
        async with self.pool.acquire() as conn, conn.transaction():
            head = await conn.fetchrow(
                "SELECT latest_version, responsible_sub FROM data.definitions"
                " WHERE kind = $1 AND id = $2 FOR UPDATE",
                kind,
                object_id,
            )
            if head is None:
                raise UnknownObject(object_id)
            if head["latest_version"] != base_version:
                raise Conflict(object_id)
            number = base_version + 1
            await conn.execute(
                "UPDATE data.definitions SET latest_version = $3 WHERE kind = $1 AND id = $2",
                kind,
                object_id,
                number,
            )
            try:
                added = await self._insert(
                    conn, (kind, object_id, number), new, head["responsible_sub"]
                )
            except asyncpg.UniqueViolationError:
                raise Conflict(object_id) from None
            if audit is not None:
                await audit(conn, added)
            return added

    async def _insert(
        self,
        conn: asyncpg.Connection,
        key: tuple[Kind, str, int],
        new: NewVersion,
        responsible: str,
    ) -> Version:
        kind, object_id, number = key
        row = await conn.fetchrow(
            "INSERT INTO data.definition_versions"
            " (kind, id, version, status, data_class, content, created_by)"
            " VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING created_at",
            kind,
            object_id,
            number,
            DRAFT,
            new.data_class,
            new.content,
            new.created_by,
        )
        if new.refs:
            await conn.executemany(
                "INSERT INTO data.definition_refs"
                " (kind, id, version, ref_kind, ref_id, ref_version)"
                " VALUES ($1, $2, $3, $4, $5, $6)",
                [
                    (kind, object_id, number, _REF_KIND[kind], ref.id, ref.version)
                    for ref in new.refs
                ],
            )
        return Version(
            kind=kind,
            id=object_id,
            version=number,
            status=DRAFT,
            responsible_sub=responsible,
            created_by=new.created_by,
            created_at=row["created_at"],
            data_class=new.data_class,
            content=new.content,
        )

    async def version(self, kind: Kind, object_id: str, version: int) -> Version | None:
        row = await self.pool.fetchrow(
            _VERSION,
            kind,
            object_id,
            version,
        )
        return None if row is None else _row(row)

    async def history(self, kind: Kind, object_id: str) -> list[Version]:
        rows = await self.pool.fetch(
            _HISTORY,
            kind,
            object_id,
        )
        return [_row(row) for row in rows]

    async def latest(self, kind: Kind, *, responsible: str | None = None) -> list[Version]:
        rows = await self.pool.fetch(
            _LATEST,
            kind,
            responsible,
        )
        return [_row(row) for row in rows]

    async def usages(self, metric_id: str, *, responsible: str) -> Usages:
        rows: Sequence[asyncpg.Record] = await self.pool.fetch(
            "SELECT r.id, r.version, r.ref_version, d.responsible_sub = $2 AS own"
            " FROM data.definition_refs r"
            " JOIN data.definitions d ON d.kind = r.kind AND d.id = r.id"
            " WHERE r.kind = 'analysis' AND r.ref_kind = 'metric' AND r.ref_id = $1"
            " ORDER BY r.id, r.version",
            metric_id,
            responsible,
        )
        own = [Usage(row["id"], row["version"], row["ref_version"]) for row in rows if row["own"]]
        return Usages(own, len(rows) - len(own))

    async def set_status(
        self,
        kind: Kind,
        object_id: str,
        version: int,
        change: StatusChange,
        *,
        audit: Finish | None = None,
    ) -> Version:
        review = change.status == REVIEWED
        async with self.pool.acquire() as conn, conn.transaction():
            updated = await conn.execute(
                "UPDATE data.definition_versions SET status = $5,"
                " reviewed_by = CASE WHEN $6 THEN $7 ELSE reviewed_by END,"
                " reviewed_at = CASE WHEN $6 THEN now() ELSE reviewed_at END,"
                " self_review = CASE WHEN $6 THEN $8 ELSE self_review END"
                " WHERE kind = $1 AND id = $2 AND version = $3 AND status = $4",
                kind,
                object_id,
                version,
                change.expected,
                change.status,
                review,
                change.by,
                change.self_review and review,
            )
            if kind == "metric" and change.status == WITHDRAWN and updated == "UPDATE 1":
                # The update holds the version row: a usage written meanwhile
                # waits for it and then finds the version withdrawn.
                used = await conn.fetchval(
                    "SELECT count(*) FROM data.usages WHERE metric_id = $1 AND metric_version = $2",
                    object_id,
                    version,
                )
                if used:
                    raise InUse(object_id)
            row = await conn.fetchrow(_VERSION, kind, object_id, version)
            if row is None:
                raise UnknownObject(object_id)
            if updated != "UPDATE 1":
                raise Conflict(object_id)
            changed = _row(row)
            if audit is not None:
                await audit(conn, changed)
            return changed

    async def handover(self, analysis_id: str, version: int) -> Handover | None:
        row = await self.pool.fetchrow(
            _HANDOVER + " WHERE analysis_id = $1 AND analysis_version = $2", analysis_id, version
        )
        return None if row is None else _handover(row)

    async def handovers(self, analysis_id: str) -> list[Handover]:
        rows = await self.pool.fetch(
            _HANDOVER + " WHERE analysis_id = $1 ORDER BY analysis_version", analysis_id
        )
        return [_handover(row) for row in rows]

    async def open_handover(self, new: Handover) -> Handover:
        """Store `new` unless the analysis version has a handover; return the stored one."""
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO data.handovers"
                " (analysis_id, analysis_version, idempotency_key, responsible_sub, object)"
                " VALUES ($1, $2, $3::uuid, $4, $5)"
                " ON CONFLICT (analysis_id, analysis_version) DO NOTHING",
                new.analysis_id,
                new.analysis_version,
                new.idempotency_key,
                new.responsible_sub,
                new.document,
            )
            row = await conn.fetchrow(
                _HANDOVER + " WHERE analysis_id = $1 AND analysis_version = $2",
                new.analysis_id,
                new.analysis_version,
            )
        return _handover(row)

    async def settle_handover(
        self,
        analysis_id: str,
        version: int,
        state: str,
        *,
        draft_id: str | None,
        draft_url: str | None,
        studio_code: str | None,
    ) -> Handover:
        row = await self.pool.fetchrow(
            "UPDATE data.handovers SET state = $3, draft_id = $4, draft_url = $5,"
            " studio_code = $6, updated_at = now()"
            " WHERE analysis_id = $1 AND analysis_version = $2"
            " RETURNING analysis_id, analysis_version, idempotency_key::text AS idempotency_key,"
            " responsible_sub, object, state, draft_id, draft_url, studio_code",
            analysis_id,
            version,
            state,
            draft_id,
            draft_url,
            studio_code,
        )
        if row is None:
            raise UnknownObject(analysis_id)
        return _handover(row)

    async def record_usage(self, usage: DashboardUsage) -> DashboardUsage:
        """Write the app's row for the metric; `UnknownObject` for a version or app not there."""
        async with self.pool.acquire() as conn, conn.transaction():
            status = await conn.fetchval(
                "SELECT status FROM data.definition_versions"
                " WHERE kind = 'metric' AND id = $1 AND version = $2 FOR SHARE",
                usage.metric_id,
                usage.metric_version,
            )
            if status is None:
                raise UnknownObject(usage.metric_id)
            if status == WITHDRAWN:
                raise Withdrawn(usage.metric_id)
            foreign = await conn.fetchval(
                "SELECT count(*) FROM data.usages WHERE app_id = $1 AND owner_sub <> $2",
                usage.app_id,
                usage.owner_sub,
            )
            if foreign:
                # The app is someone else's: answered as an app that is not there.
                raise UnknownObject(usage.app_id)
            row = await conn.fetchrow(
                "INSERT INTO data.usages"
                " (app_id, metric_id, metric_version, owner_sub, title, url, state)"
                " VALUES ($1, $2, $3, $4, $5, $6, COALESCE($7, 'entwurf_in_studio'))"
                " ON CONFLICT (app_id, metric_id) DO UPDATE SET"
                " metric_version = EXCLUDED.metric_version, title = EXCLUDED.title,"
                " url = EXCLUDED.url, state = COALESCE($7, data.usages.state), updated_at = now()"
                " RETURNING app_id, metric_id, metric_version, owner_sub, title, url, state",
                usage.app_id,
                usage.metric_id,
                usage.metric_version,
                usage.owner_sub,
                usage.title,
                usage.url,
                usage.state,
            )
        return _usage(row)

    async def drop_usages(self, app_id: str, *, owner: str, metric_id: str | None = None) -> int:
        """Delete the owner's rows of the app (of one metric only with `metric_id`)."""
        done: str = await self.pool.execute(
            "DELETE FROM data.usages WHERE app_id = $1 AND owner_sub = $2"
            " AND ($3::text IS NULL OR metric_id = $3)",
            app_id,
            owner,
            metric_id,
        )
        return int(done.rsplit(" ", 1)[-1])

    async def dashboards(self, metric_id: str, version: int | None = None) -> list[DashboardUsage]:
        rows = await self.pool.fetch(
            _USAGE + " WHERE metric_id = $1 AND ($2::integer IS NULL OR metric_version = $2)"
            " ORDER BY app_id",
            metric_id,
            version,
        )
        return [_usage(row) for row in rows]
