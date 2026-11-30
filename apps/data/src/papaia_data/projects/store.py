"""What the guided dialog keeps in `data-db`: the person's projects (migrations 0004, 0010).

Every read and write names the owner: a project of someone else is the same
`None` (or `UnknownObject`) as a project that does not exist (DAT-01-A5). The
store keeps what the dialog decided; the rules of the steps are in
`papaia_data.projects.dialog`.
"""

from __future__ import annotations

from typing import Final, Protocol

import asyncpg

from papaia_data.definitions.store import Conflict, PostgresStore, UnknownObject
from papaia_data.me.store import Project

__all__ = ["PostgresProjectStore", "ProjectStore"]


class ProjectStore(Protocol):
    async def create(self, owner: str, project: Project) -> Project:
        """Conflict when the id exists already."""
        ...

    async def get(self, owner: str, project_id: str) -> Project | None: ...
    async def mine(self, owner: str) -> list[Project]: ...

    async def save(self, owner: str, project: Project) -> Project:
        """Title, step, state, selection and analysis; UnknownObject unless it is the owner's."""
        ...


# Full statements, never assembled from parts.
_ONE: Final = (
    "SELECT id, title, step, state, question_text, created_at, updated_at,"
    " preselected_metric, selection, analysis_id, analysis_version"
    " FROM data.projects WHERE id = $1 AND owner_sub = $2"
)
_MINE: Final = (
    "SELECT id, title, step, state, question_text, created_at, updated_at,"
    " preselected_metric, selection, analysis_id, analysis_version"
    " FROM data.projects WHERE owner_sub = $1 ORDER BY updated_at DESC, id"
)
_CREATE: Final = (
    "INSERT INTO data.projects (id, owner_sub, title, step, state, question_text, selection)"
    " VALUES ($1, $2, $3, $4, $5, $6, $7)"
    " RETURNING id, title, step, state, question_text, created_at, updated_at,"
    " preselected_metric, selection, analysis_id, analysis_version"
)
_SAVE: Final = (
    "UPDATE data.projects SET title = $3, step = $4, state = $5, selection = $6,"
    " analysis_id = $7, analysis_version = $8, updated_at = now()"
    " WHERE id = $1 AND owner_sub = $2"
    " RETURNING id, title, step, state, question_text, created_at, updated_at,"
    " preselected_metric, selection, analysis_id, analysis_version"
)


def _project(row: asyncpg.Record) -> Project:
    return Project(**{name: row[name] for name in Project.__dataclass_fields__})


class PostgresProjectStore:
    """The store on `data-db`; uses the pool of the definition store (opened with it)."""

    def __init__(self, definitions: PostgresStore) -> None:
        self._definitions = definitions

    @property
    def _pool(self) -> asyncpg.Pool:
        return self._definitions.pool

    async def create(self, owner: str, project: Project) -> Project:
        try:
            row = await self._pool.fetchrow(
                _CREATE,
                project.id,
                owner,
                project.title,
                project.step,
                project.state,
                project.question_text,
                project.selection,
            )
        except asyncpg.UniqueViolationError:
            raise Conflict(project.id) from None
        return _project(row)

    async def get(self, owner: str, project_id: str) -> Project | None:
        row = await self._pool.fetchrow(_ONE, project_id, owner)
        return None if row is None else _project(row)

    async def mine(self, owner: str) -> list[Project]:
        return [_project(row) for row in await self._pool.fetch(_MINE, owner)]

    async def save(self, owner: str, project: Project) -> Project:
        row = await self._pool.fetchrow(
            _SAVE,
            project.id,
            owner,
            project.title,
            project.step,
            project.state,
            project.selection,
            project.analysis_id,
            project.analysis_version,
        )
        if row is None:
            raise UnknownObject(project.id)
        return _project(row)
