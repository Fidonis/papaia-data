"""What the task source keeps and reads in `data-db` (migration 0008).

- `data.metric_requests`: a person asks for a metric that does not exist yet
  (d&a 1.10 step 3, RE-53). One open request per project; it ends once, when
  a recipient creates the metric with its `request_id` (`angelegt`) or refuses
  it with a reason (`abgelehnt`). Ending it opens the project again at step 3
  (`kennzahl`), with the new metric preselected (`data.projects.
  preselected_metric`), in the same transaction.
- Pending reviews are read from the definitions: the latest version of every
  metric while it is a draft (d&a 1.4).
- The notice of an ended request is the request itself, for its requester,
  until the project is saved again after the end (`updated_at` moves on).

Who receives which task is decided in `papaia_data.tasks.api`, from the
responsible persons this store names; the store holds no role.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

import asyncpg

from papaia_data.definitions.store import Conflict, PostgresStore, UnknownObject

__all__ = [
    "ABGELEHNT",
    "ANGELEGT",
    "OFFEN",
    "Closing",
    "MetricRequest",
    "NewRequest",
    "PendingReview",
    "PostgresTaskStore",
    "TaskStore",
]

OFFEN: Final = "offen"
ANGELEGT: Final = "angelegt"
ABGELEHNT: Final = "abgelehnt"


@dataclass(frozen=True)
class NewRequest:
    """A person's request for a metric to the recipients of `dataset_id` or `metric_id`."""

    project_id: str
    requester_sub: str
    requester_name: str | None
    dataset_id: str
    metric_id: str | None = None


@dataclass(frozen=True)
class MetricRequest:
    """A stored request with the names and responsible persons it is shown with."""

    id: str
    project_id: str
    project_title: str
    requester_sub: str
    requester_name: str | None
    dataset_id: str
    dataset_title: str
    dataset_responsible: str
    metric_id: str | None
    metric_responsible: str | None
    state: str
    created_at: datetime
    closed_by: str | None = None
    closed_by_name: str | None = None
    closed_at: datetime | None = None
    reason: str | None = None
    created_metric_id: str | None = None
    created_metric_title: str | None = None


@dataclass(frozen=True)
class Closing:
    """The end of a request: `angelegt` with the new metric, or `abgelehnt` with a reason."""

    state: str
    by: str
    by_name: str | None
    reason: str | None = None
    metric_id: str | None = None


@dataclass(frozen=True)
class PendingReview:
    """The latest version of a metric while it is a draft."""

    metric_id: str
    version: int
    title: str
    created_by: str
    created_at: datetime


class TaskStore(Protocol):
    async def open_request(self, request_id: str, new: NewRequest) -> MetricRequest:
        """UnknownObject unless the project is the requester's; Conflict if one is open."""
        ...

    async def request(self, request_id: str) -> MetricRequest | None: ...
    async def open_requests(self) -> list[MetricRequest]: ...

    async def close_request(self, request_id: str, closing: Closing) -> MetricRequest:
        """UnknownObject for an unknown request; Conflict when it has ended already."""
        ...

    async def notices(self, requester_sub: str) -> list[MetricRequest]: ...
    async def pending_reviews(self) -> list[PendingReview]: ...


_REQUESTS: Final = (
    "SELECT r.id, r.project_id, p.title AS project_title, r.requester_sub, r.requester_name,"
    " r.dataset_id, dv.content ->> 'title' AS dataset_title,"
    " dd.responsible_sub AS dataset_responsible, r.metric_id,"
    " md.responsible_sub AS metric_responsible, r.state, r.created_at, r.closed_by,"
    " r.closed_by_name, r.closed_at, r.reason, r.created_metric_id,"
    " cv.content ->> 'title' AS created_metric_title"
    " FROM data.metric_requests r"
    " JOIN data.projects p ON p.id = r.project_id"
    " JOIN data.definitions dd ON dd.kind = 'dataset' AND dd.id = r.dataset_id"
    " JOIN data.definition_versions dv"
    "   ON dv.kind = dd.kind AND dv.id = dd.id AND dv.version = dd.latest_version"
    " LEFT JOIN data.definitions md ON md.kind = 'metric' AND md.id = r.metric_id"
    " LEFT JOIN data.definitions cd ON cd.kind = 'metric' AND cd.id = r.created_metric_id"
    " LEFT JOIN data.definition_versions cv"
    "   ON cv.kind = cd.kind AND cv.id = cd.id AND cv.version = cd.latest_version"
)
_PENDING: Final = (
    "SELECT v.id, v.version, v.content ->> 'title' AS title, v.created_by, v.created_at"
    " FROM data.definitions d JOIN data.definition_versions v"
    "   ON v.kind = d.kind AND v.id = d.id AND v.version = d.latest_version"
    " WHERE d.kind = 'metric' AND v.status = 'entwurf' ORDER BY v.id"
)


def _request(row: asyncpg.Record) -> MetricRequest:
    return MetricRequest(**{name: row[name] for name in MetricRequest.__dataclass_fields__})


class PostgresTaskStore:
    """The store on `data-db`; uses the pool of the definition store (opened with it)."""

    def __init__(self, definitions: PostgresStore) -> None:
        self._definitions = definitions

    @property
    def _pool(self) -> asyncpg.Pool:
        return self._definitions.pool

    async def open_request(self, request_id: str, new: NewRequest) -> MetricRequest:
        async with self._pool.acquire() as conn, conn.transaction():
            owned = await conn.fetchval(
                "SELECT 1 FROM data.projects WHERE id = $1 AND owner_sub = $2 FOR UPDATE",
                new.project_id,
                new.requester_sub,
            )
            if owned is None:
                raise UnknownObject(new.project_id)
            try:
                await conn.execute(
                    "INSERT INTO data.metric_requests (id, project_id, requester_sub,"
                    " requester_name, dataset_id, metric_id) VALUES ($1, $2, $3, $4, $5, $6)",
                    request_id,
                    new.project_id,
                    new.requester_sub,
                    new.requester_name,
                    new.dataset_id,
                    new.metric_id,
                )
            except asyncpg.UniqueViolationError:
                raise Conflict(new.project_id) from None
            except asyncpg.ForeignKeyViolationError:
                raise UnknownObject(new.dataset_id) from None
            await conn.execute(
                "UPDATE data.projects SET state = 'wartet_auf_kennzahl', updated_at = now()"
                " WHERE id = $1",
                new.project_id,
            )
            row = await conn.fetchrow(_REQUESTS + " WHERE r.id = $1", request_id)
        return _request(row)

    async def request(self, request_id: str) -> MetricRequest | None:
        row = await self._pool.fetchrow(_REQUESTS + " WHERE r.id = $1", request_id)
        return None if row is None else _request(row)

    async def open_requests(self) -> list[MetricRequest]:
        rows = await self._pool.fetch(_REQUESTS + " WHERE r.state = 'offen' ORDER BY r.id")
        return [_request(row) for row in rows]

    async def close_request(self, request_id: str, closing: Closing) -> MetricRequest:
        async with self._pool.acquire() as conn, conn.transaction():
            project_id = await conn.fetchval(
                "UPDATE data.metric_requests SET state = $2, closed_by = $3,"
                " closed_by_name = $4, reason = $5, created_metric_id = $6, closed_at = now()"
                " WHERE id = $1 AND state = 'offen' RETURNING project_id",
                request_id,
                closing.state,
                closing.by,
                closing.by_name,
                closing.reason,
                closing.metric_id,
            )
            if project_id is None:
                known = await conn.fetchval(
                    "SELECT 1 FROM data.metric_requests WHERE id = $1", request_id
                )
                raise (UnknownObject if known is None else Conflict)(request_id)
            # now() is the time of the transaction: the notice holds until a later save.
            await conn.execute(
                "UPDATE data.projects SET state = 'offen', step = 'kennzahl',"
                " preselected_metric = $2, updated_at = now() WHERE id = $1",
                project_id,
                closing.metric_id,
            )
            row = await conn.fetchrow(_REQUESTS + " WHERE r.id = $1", request_id)
        return _request(row)

    async def notices(self, requester_sub: str) -> list[MetricRequest]:
        rows = await self._pool.fetch(
            _REQUESTS + " WHERE r.requester_sub = $1 AND r.state <> 'offen'"
            " AND p.updated_at <= r.closed_at ORDER BY r.id",
            requester_sub,
        )
        return [_request(row) for row in rows]

    async def pending_reviews(self) -> list[PendingReview]:
        rows = await self._pool.fetch(_PENDING)
        return [
            PendingReview(
                metric_id=row["id"],
                version=row["version"],
                title=row["title"],
                created_by=row["created_by"],
                created_at=row["created_at"],
            )
            for row in rows
        ]
