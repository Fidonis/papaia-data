"""Task store double in memory, with the rules of the PostgreSQL store.

`test_tasks_store.py` runs the same contract tests against this double and
against `PostgresTaskStore` (`make test-db`), so the double cannot drift from
it. Definitions and projects come from the doubles it is built on.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

from definitions_double import MemoryStore
from me_double import MemoryMeStore

from papaia_data.definitions.model import DRAFT
from papaia_data.definitions.store import Conflict, UnknownObject
from papaia_data.tasks.store import OFFEN, Closing, MetricRequest, NewRequest, PendingReview


class MemoryTaskStore:
    def __init__(self, definitions: MemoryStore, me: MemoryMeStore) -> None:
        self.definitions = definitions
        self.me = me
        self.stored: dict[str, dict[str, object]] = {}

    def _latest(self, kind: str, object_id: str | None) -> tuple[str, str] | None:
        """Responsible person and title of the latest version, if the object exists."""
        head = self.definitions.heads.get((kind, object_id or ""))
        if head is None:
            return None
        version = self.definitions.versions[(kind, object_id or "", head["latest_version"])]
        return head["responsible_sub"], str(version.content["title"])

    def _shown(self, request_id: str) -> MetricRequest | None:
        row = self.stored.get(request_id)
        if row is None or row["project_id"] not in self.me.projects_by_id:
            # The project was deleted, and its requests with it.
            self.stored.pop(request_id, None)
            return None
        _, project = self.me.projects_by_id[str(row["project_id"])]
        dataset = self._latest("dataset", str(row["dataset_id"]))
        metric = self._latest("metric", row.get("metric_id"))  # type: ignore[arg-type]
        created = self._latest("metric", row.get("created_metric_id"))  # type: ignore[arg-type]
        assert dataset is not None
        return MetricRequest(
            project_title=project.title,
            dataset_title=dataset[1],
            dataset_responsible=dataset[0],
            metric_responsible=None if metric is None else metric[0],
            created_metric_title=None if created is None else created[1],
            **row,  # type: ignore[arg-type]
        )

    async def open_request(self, request_id: str, new: NewRequest) -> MetricRequest:
        found = self.me.projects_by_id.get(new.project_id)
        if found is None or found[0] != new.requester_sub:
            raise UnknownObject(new.project_id)
        if self._latest("dataset", new.dataset_id) is None or (
            new.metric_id is not None and self._latest("metric", new.metric_id) is None
        ):
            raise UnknownObject(new.dataset_id)
        if any(r.project_id == new.project_id for r in await self.open_requests()):
            raise Conflict(new.project_id)
        now = datetime.now(UTC)
        self.stored[request_id] = {
            "id": request_id,
            "project_id": new.project_id,
            "requester_sub": new.requester_sub,
            "requester_name": new.requester_name,
            "dataset_id": new.dataset_id,
            "metric_id": new.metric_id,
            "state": OFFEN,
            "created_at": now,
        }
        owner, project = found
        self.me.projects_by_id[new.project_id] = (
            owner,
            dataclasses.replace(project, state="wartet_auf_kennzahl", updated_at=now),
        )
        shown = self._shown(request_id)
        assert shown is not None
        return shown

    async def request(self, request_id: str) -> MetricRequest | None:
        return self._shown(request_id)

    def _all(self) -> list[MetricRequest]:
        shown = (self._shown(request_id) for request_id in sorted(self.stored))
        return [request for request in shown if request is not None]

    async def open_requests(self) -> list[MetricRequest]:
        return [r for r in self._all() if r.state == OFFEN]

    async def close_request(self, request_id: str, closing: Closing) -> MetricRequest:
        found = self._shown(request_id)
        if found is None:
            raise UnknownObject(request_id)
        if found.state != OFFEN:
            raise Conflict(request_id)
        now = datetime.now(UTC)
        self.stored[request_id].update(
            state=closing.state,
            closed_by=closing.by,
            closed_by_name=closing.by_name,
            reason=closing.reason,
            created_metric_id=closing.metric_id,
            closed_at=now,
        )
        owner, project = self.me.projects_by_id[found.project_id]
        self.me.projects_by_id[found.project_id] = (
            owner,
            dataclasses.replace(
                project,
                state="offen",
                step="kennzahl",
                preselected_metric=closing.metric_id,
                updated_at=now,
            ),
        )
        shown = self._shown(request_id)
        assert shown is not None
        return shown

    async def notices(self, requester_sub: str) -> list[MetricRequest]:
        return [
            r
            for r in self._all()
            if r.requester_sub == requester_sub
            and r.closed_at is not None
            and self.me.projects_by_id[r.project_id][1].updated_at <= r.closed_at
        ]

    async def pending_reviews(self) -> list[PendingReview]:
        found = []
        for (kind, object_id), head in sorted(self.definitions.heads.items()):
            version = self.definitions.versions[(kind, object_id, head["latest_version"])]
            if kind == "metric" and version.status == DRAFT:
                found.append(
                    PendingReview(
                        metric_id=object_id,
                        version=version.version,
                        title=str(version.content["title"]),
                        created_by=version.created_by,
                        created_at=version.created_at,
                    )
                )
        return found
