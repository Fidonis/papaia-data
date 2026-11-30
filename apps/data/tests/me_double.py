"""Store double of the personal-area module API in memory, with the rules of the PostgreSQL store.

`test_me_store.py` runs the same contract tests against this double and
against `PostgresMeStore` (`make test-db`), so the double cannot drift from it.
The definitions come from the definition store double it is built on.
"""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from definitions_double import MemoryStore

from papaia_data.me.store import (
    Answer,
    Attempt,
    Counts,
    GroupState,
    JournalProjects,
    KeyInUse,
    KeyReused,
    OwnDefinition,
    Project,
    Stale,
)


class MemoryMeStore:
    def __init__(self, definitions: MemoryStore) -> None:
        self.definitions = definitions
        self.projects_by_id: dict[str, tuple[str, Project]] = {}
        self.groups: dict[tuple[str, str], GroupState] = {}
        self.requests: dict[tuple[str, str, str, str], tuple[str, Answer]] = {}
        self.applied_seq = 0

    # --- what the dialog of a later change writes; the tests seed with it ---
    def add_project(
        self, owner: str, project_id: str, question: str, title: str = "Vorhaben"
    ) -> None:
        now = datetime.now(UTC)
        self.projects_by_id[project_id] = (
            owner,
            Project(project_id, title, "frage", "offen", question, now, now),
        )

    def touch_project(self, project_id: str) -> None:
        """The dialog saved the project: a later change of a later ticket."""
        owner, project = self.projects_by_id[project_id]
        later = project.updated_at + timedelta(seconds=1)
        self.projects_by_id[project_id] = (owner, dataclasses.replace(project, updated_at=later))

    # --- the store -----------------------------------------------------------
    async def remembered(self, attempt: Attempt) -> Answer | None:
        found = self.requests.get(_request_key(attempt))
        if found is None:
            return None
        fingerprint, answer = found
        if fingerprint != attempt.fingerprint:
            raise KeyReused(attempt.key)
        return copy.deepcopy(answer)

    def _remember(self, attempt: Attempt, answer: Answer) -> None:
        if _request_key(attempt) in self.requests:
            raise KeyInUse(attempt.key)
        self.requests[_request_key(attempt)] = (attempt.fingerprint, copy.deepcopy(answer))

    async def group(self, sub: str, group: str) -> GroupState:
        return copy.deepcopy(self.groups.get((sub, group), GroupState(0, {})))

    async def replace_group(
        self,
        attempt: Attempt,
        group: str,
        base_version: int,
        values: dict[str, Any],
        answer: Callable[[int], Answer],
    ) -> Answer:
        current = self.groups.get((attempt.sub, group), GroupState(0, {}))
        if current.version != base_version:
            raise Stale(current.version)
        result = answer(base_version + 1)
        self._remember(attempt, result)
        self.groups[(attempt.sub, group)] = GroupState(base_version + 1, copy.deepcopy(values))
        return result

    async def erase_projects(
        self, attempt: Attempt, journal: JournalProjects, answer: Callable[[int], Answer]
    ) -> Answer:
        own = sorted(pid for pid, (owner, _) in self.projects_by_id.items() if owner == attempt.sub)
        result = answer(len(own))
        if _request_key(attempt) in self.requests:
            raise KeyInUse(attempt.key)
        seq = await journal(own)
        if seq is not None:
            self.applied_seq = max(self.applied_seq, seq)
        self._remember(attempt, result)
        for pid in own:
            del self.projects_by_id[pid]
        return result

    async def erasure_seq(self) -> int:
        return self.applied_seq

    async def reapply_erase(self, seq: int, project_id: str) -> int:
        deleted = 1 if self.projects_by_id.pop(project_id, None) is not None else 0
        self.applied_seq = max(self.applied_seq, seq)
        return deleted

    async def counts(self, sub: str) -> Counts:
        own = await self.own_definitions(sub)
        used = sum(1 for d in own if d.used)
        projects = sum(1 for owner, _ in self.projects_by_id.values() if owner == sub)
        return Counts(projects=projects, definitions=len(own) - used, used_definitions=used)

    async def projects(self, sub: str) -> list[Project]:
        return sorted(
            (p for owner, p in self.projects_by_id.values() if owner == sub), key=lambda p: p.id
        )

    async def own_definitions(self, sub: str) -> list[OwnDefinition]:
        store = self.definitions
        # A version that another version builds on is in use (metric -> dataset,
        # analysis -> metric); the latest version of the definition does not matter.
        referred: set[tuple[str, str]] = set()
        for kind, _object_id, _number, ref_id, _ref_version in store.refs:
            target = "dataset" if kind == "metric" else "metric"
            referred.add((target, ref_id))
        found = []
        for (kind, object_id), head in sorted(store.heads.items()):
            if head["responsible_sub"] != sub:
                continue
            latest = store.versions[(kind, object_id, head["latest_version"])]
            found.append(
                OwnDefinition(
                    kind=latest.kind,
                    id=object_id,
                    latest_version=latest.version,
                    status=latest.status,
                    data_class=latest.data_class,
                    created_at=latest.created_at,
                    content=copy.deepcopy(dict(latest.content)),
                    used=(kind, object_id) in referred,
                )
            )
        return found


def _request_key(attempt: Attempt) -> tuple[str, str, str, str]:
    return (attempt.sub, attempt.method, attempt.path, attempt.key)


def seed_projects(store: MemoryMeStore, owner: str, questions: Sequence[str]) -> list[str]:
    ids = []
    for number, question in enumerate(questions, start=1):
        project_id = f"{owner[:8]}-{number}"
        store.add_project(owner, project_id, question)
        ids.append(project_id)
    return ids
