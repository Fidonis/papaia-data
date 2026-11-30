"""Store of the guided dialog's projects: contract tests against the double and PostgreSQL.

Every test runs against `MemoryProjectStore` (in `make test`) and against
`PostgresProjectStore` on a real server (marker `db`, `make test-db`). They
drop and recreate the schema `data`: never point `DATA_TEST_DATABASE_URL` at
a database that matters.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from definitions_double import MemoryStore
from me_double import MemoryMeStore
from projects_double import MemoryProjectStore
from test_definitions_store import _reset, _settings

from papaia_data.definitions.store import Conflict, PostgresStore, UnknownObject
from papaia_data.me.store import MeStore, PostgresMeStore, Project
from papaia_data.projects.store import PostgresProjectStore, ProjectStore

ANNA, BEN = "anna", "ben"
SELECTION = {
    "suggestion": "proposal",
    "dataset": {"id": "auftraege", "version": 1},
    "metric": {"id": "auftragswert", "version": 2},
    "dimension": "region",
}


@dataclass(frozen=True)
class Under:
    projects: ProjectStore
    me: MeStore


type Scenario = Callable[[Under], Awaitable[None]]
type Runner = Callable[[Scenario], None]


def _memory(scenario: Scenario) -> None:
    me = MemoryMeStore(MemoryStore())
    asyncio.run(scenario(Under(MemoryProjectStore(me), me)))


def _postgres(scenario: Scenario) -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        definitions = PostgresStore(settings)
        await definitions.open()
        try:
            await scenario(Under(PostgresProjectStore(definitions), PostgresMeStore(definitions)))
        finally:
            await definitions.close()

    asyncio.run(main())


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def using(request: pytest.FixtureRequest) -> Runner:
    return _postgres if request.param == "postgres" else _memory


def _new(project_id: str = "p-0123456789abcdef", step: str = "frage") -> Project:
    now = datetime.now(UTC)
    return Project(project_id, "Umsatz je Region", step, "offen", "Wie hoch?", now, now)


def test_a_project_is_read_back_by_its_owner_only(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        created = await under.projects.create(ANNA, _new())
        assert (created.step, created.state, created.selection) == ("frage", "offen", {})
        assert created.analysis_id is None

        assert await under.projects.get(ANNA, created.id) == created
        assert await under.projects.get(BEN, created.id) is None
        assert await under.projects.mine(BEN) == []
        assert [p.id for p in await under.projects.mine(ANNA)] == [created.id]

    using(scenario)


def test_saving_keeps_selection_step_and_analysis(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        created = await under.projects.create(ANNA, _new())
        changed = dataclasses.replace(
            created,
            title="Neuer Titel",
            step="uebergeben",
            state="entwurf_in_studio",
            selection=SELECTION,
            analysis_id=created.id,
            analysis_version=2,
        )
        saved = await under.projects.save(ANNA, changed)
        assert saved.updated_at > created.updated_at
        again = await under.projects.get(ANNA, created.id)
        assert again is not None
        assert (again.title, again.step, again.state) == (
            "Neuer Titel",
            "uebergeben",
            "entwurf_in_studio",
        )
        assert again.selection == SELECTION
        assert (again.analysis_id, again.analysis_version) == (created.id, 2)
        assert again.question_text == "Wie hoch?"
        # The personal area counts the same project.
        assert (await under.me.counts(ANNA)).projects == 1

    using(scenario)


def test_nobody_saves_a_project_of_someone_else(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        created = await under.projects.create(ANNA, _new())
        with pytest.raises(UnknownObject):
            await under.projects.save(BEN, dataclasses.replace(created, title="Fremd"))
        with pytest.raises(UnknownObject):
            await under.projects.save(ANNA, _new("p-ffffffffffffffff"))
        kept = await under.projects.get(ANNA, created.id)
        assert kept is not None and kept.title == "Umsatz je Region"

    using(scenario)


def test_an_id_is_taken_once(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        await under.projects.create(ANNA, _new())
        with pytest.raises(Conflict):
            await under.projects.create(BEN, _new())

    using(scenario)


def test_the_latest_change_comes_first(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        first = await under.projects.create(ANNA, _new("p-0000000000000001"))
        await under.projects.create(ANNA, _new("p-0000000000000002"))
        await under.projects.save(ANNA, dataclasses.replace(first, step="datensatz"))
        assert [p.id for p in await under.projects.mine(ANNA)] == [
            "p-0000000000000001",
            "p-0000000000000002",
        ]

    using(scenario)
