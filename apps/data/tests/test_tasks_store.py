"""Store of the task source: contract tests against the double and PostgreSQL.

Every test runs against `MemoryTaskStore` (in `make test`) and against
`PostgresTaskStore` on a real server (marker `db`, `make test-db`). They drop
and recreate the schema `data`: never point `DATA_TEST_DATABASE_URL` at a
database that matters.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import pytest
from definitions_double import DATASET, METRIC, MemoryStore, body
from me_double import MemoryMeStore
from tasks_double import MemoryTaskStore
from test_definitions_store import _connect, _reset, _settings

from papaia_data.definitions.model import Ref
from papaia_data.definitions.store import (
    Conflict,
    NewVersion,
    PostgresStore,
    StatusChange,
    Store,
    UnknownObject,
)
from papaia_data.me.store import Answer, Attempt, MeStore, PostgresMeStore
from papaia_data.tasks.store import Closing, NewRequest, PostgresTaskStore, TaskStore

ANNA, OLGA, BEN = "anna", "olga", "ben"

type AddProject = Callable[[str, str, str], Awaitable[None]]


@dataclass(frozen=True)
class Under:
    definitions: Store
    me: MeStore
    tasks: TaskStore
    add_project: AddProject


type Scenario = Callable[[Under], Awaitable[None]]
type Runner = Callable[[Scenario], None]


def _memory(scenario: Scenario) -> None:
    definitions = MemoryStore()
    me = MemoryMeStore(definitions)

    async def add(owner: str, project_id: str, title: str) -> None:
        me.add_project(owner, project_id, "Frage", title)

    asyncio.run(scenario(Under(definitions, me, MemoryTaskStore(definitions, me), add)))


def _postgres_runner() -> Runner:
    settings = _settings()

    def run(scenario: Scenario) -> None:
        async def main() -> None:
            await _reset(settings)
            definitions = PostgresStore(settings)
            await definitions.open()
            conn = await _connect(settings)

            async def add(owner: str, project_id: str, title: str) -> None:
                await conn.execute(
                    "INSERT INTO data.projects (id, owner_sub, title, question_text)"
                    " VALUES ($1, $2, $3, 'Frage')",
                    project_id,
                    owner,
                    title,
                )

            try:
                await scenario(
                    Under(
                        definitions,
                        PostgresMeStore(definitions),
                        PostgresTaskStore(definitions),
                        add,
                    )
                )
            finally:
                await conn.close()
                await definitions.close()

        asyncio.run(main())

    return run


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def using(request: pytest.FixtureRequest) -> Runner:
    if request.param == "postgres":
        return _postgres_runner()
    return _memory


async def _seed(under: Under) -> None:
    """Olga's dataset and metric (draft), Anna's project."""
    await under.definitions.create(
        "dataset", "auftraege", NewVersion(body(DATASET), "internal", OLGA)
    )
    await under.definitions.create(
        "metric",
        "auftragswert",
        NewVersion(body(METRIC), "internal", OLGA, (Ref("auftraege", 1),)),
    )
    await under.add_project(ANNA, "p-1", "Retourenquote")


def _new(metric: str | None = None, owner: str = ANNA) -> NewRequest:
    return NewRequest("p-1", owner, "Anna Beispiel", "auftraege", metric)


def test_pending_reviews_are_the_latest_drafts_of_metrics(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        await _seed(under)
        (pending,) = await under.tasks.pending_reviews()
        assert (pending.metric_id, pending.version, pending.title) == (
            "auftragswert",
            1,
            "Auftragswert",
        )
        assert pending.created_by == OLGA
        change = StatusChange("entwurf", "geprueft", BEN)
        await under.definitions.set_status("metric", "auftragswert", 1, change)
        assert await under.tasks.pending_reviews() == []
        new = NewVersion(body(METRIC, title="Neu"), "internal", OLGA, (Ref("auftraege", 1),))
        await under.definitions.add_version("metric", "auftragswert", 1, new)
        (pending,) = await under.tasks.pending_reviews()
        assert (pending.version, pending.title) == (2, "Neu")

    using(scenario)


def test_a_request_is_opened_for_the_owners_project_only(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        await _seed(under)
        with pytest.raises(UnknownObject):
            await under.tasks.open_request("req-00000000000000a1", _new(owner=BEN))
        opened = await under.tasks.open_request("req-00000000000000a1", _new())
        assert (opened.state, opened.project_title, opened.dataset_title) == (
            "offen",
            "Retourenquote",
            "Aufträge",
        )
        assert (opened.dataset_responsible, opened.metric_responsible) == (OLGA, None)
        (project,) = await under.me.projects(ANNA)
        assert project.state == "wartet_auf_kennzahl"
        with pytest.raises(Conflict):
            await under.tasks.open_request("req-00000000000000a2", _new())
        assert [r.id for r in await under.tasks.open_requests()] == ["req-00000000000000a1"]
        found = await under.tasks.request("req-00000000000000a1")
        assert found == opened
        assert await under.tasks.request("req-00000000000000ff") is None

    using(scenario)


def test_a_request_about_a_metric_names_its_responsible_person(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        await _seed(under)
        opened = await under.tasks.open_request("req-00000000000000b1", _new("auftragswert"))
        assert opened.metric_responsible == OLGA

    using(scenario)


def test_closing_ends_the_request_once_and_reopens_the_project_at_step_3(
    using: Runner,
) -> None:
    async def scenario(under: Under) -> None:
        await _seed(under)
        await under.tasks.open_request("req-00000000000000c1", _new())
        assert await under.tasks.notices(ANNA) == []
        closing = Closing("angelegt", OLGA, "Olga Muster", metric_id="auftragswert")
        closed = await under.tasks.close_request("req-00000000000000c1", closing)
        assert (closed.state, closed.created_metric_id, closed.created_metric_title) == (
            "angelegt",
            "auftragswert",
            "Auftragswert",
        )
        assert closed.closed_at is not None
        with pytest.raises(Conflict):
            await under.tasks.close_request("req-00000000000000c1", closing)
        with pytest.raises(UnknownObject):
            await under.tasks.close_request("req-00000000000000ff", closing)
        assert await under.tasks.open_requests() == []
        (project,) = await under.me.projects(ANNA)
        assert (project.state, project.step, project.preselected_metric) == (
            "offen",
            "kennzahl",
            "auftragswert",
        )
        (notice,) = await under.tasks.notices(ANNA)
        assert notice.id == "req-00000000000000c1"
        assert await under.tasks.notices(OLGA) == []
        # A second request of the project after the first one ended.
        await under.tasks.open_request("req-00000000000000c2", _new())
        refused = await under.tasks.close_request(
            "req-00000000000000c2", Closing("abgelehnt", OLGA, None, reason="Nein")
        )
        assert (refused.state, refused.reason) == ("abgelehnt", "Nein")
        (project,) = await under.me.projects(ANNA)
        assert project.preselected_metric is None

    using(scenario)


def test_erasing_the_projects_removes_their_requests(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        await _seed(under)
        await under.tasks.open_request("req-00000000000000d1", _new())
        attempt = Attempt(ANNA, "POST", "/erase", "00000000-0000-4000-8000-000000000001", "f" * 64)

        async def journal(ids: object) -> None:
            return None

        await under.me.erase_projects(attempt, journal, lambda n: Answer(200, {"deleted": n}))
        assert await under.tasks.open_requests() == []
        assert await under.tasks.notices(ANNA) == []

    using(scenario)
