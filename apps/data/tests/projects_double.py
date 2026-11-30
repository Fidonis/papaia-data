"""Store double of the guided dialog's projects in memory, with the rules of the PostgreSQL store.

It keeps the projects in the personal-area double (`MemoryMeStore.projects_by_id`),
so the personal area, the task source and the dialog see the same projects,
as they share `data.projects`. `test_projects_store.py` runs the same contract
tests against this double and against `PostgresProjectStore` (`make test-db`).
"""

from __future__ import annotations

import copy
import dataclasses
from datetime import UTC, datetime, timedelta

from me_double import MemoryMeStore

from papaia_data.definitions.store import Conflict, UnknownObject
from papaia_data.me.store import Project


class MemoryProjectStore:
    def __init__(self, me: MemoryMeStore) -> None:
        self.me = me

    async def create(self, owner: str, project: Project) -> Project:
        if project.id in self.me.projects_by_id:
            raise Conflict(project.id)
        now = datetime.now(UTC)
        stored = dataclasses.replace(
            project, selection=copy.deepcopy(project.selection), created_at=now, updated_at=now
        )
        self.me.projects_by_id[project.id] = (owner, stored)
        return stored

    async def get(self, owner: str, project_id: str) -> Project | None:
        found = self.me.projects_by_id.get(project_id)
        if found is None or found[0] != owner:
            return None
        return copy.deepcopy(found[1])

    async def mine(self, owner: str) -> list[Project]:
        own = [copy.deepcopy(p) for o, p in self.me.projects_by_id.values() if o == owner]
        return sorted(own, key=lambda p: (-p.updated_at.timestamp(), p.id))

    async def save(self, owner: str, project: Project) -> Project:
        found = self.me.projects_by_id.get(project.id)
        if found is None or found[0] != owner:
            raise UnknownObject(project.id)
        old = found[1]
        # now() moves on in the database; here at least by a microsecond.
        later = max(datetime.now(UTC), old.updated_at + timedelta(microseconds=1))
        stored = dataclasses.replace(
            old,
            title=project.title,
            step=project.step,
            state=project.state,
            selection=copy.deepcopy(project.selection),
            analysis_id=project.analysis_id,
            analysis_version=project.analysis_version,
            updated_at=later,
        )
        self.me.projects_by_id[project.id] = (owner, stored)
        return copy.deepcopy(stored)
