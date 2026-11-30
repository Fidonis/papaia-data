"""Store of the personal-area module API: contract tests against the double and PostgreSQL.

Every contract test runs against `MemoryMeStore` (in `make test`) and against
`PostgresMeStore` on a real server (marker `db`, `make test-db`). They drop and
recreate the schema `data`: never point `DATA_TEST_DATABASE_URL` at a database
that matters.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import asyncpg
import pytest
from definitions_double import DATASET, METRIC, MemoryStore, body
from me_double import MemoryMeStore
from test_definitions_store import _connect, _reset, _settings

from papaia_data.definitions.model import Ref
from papaia_data.definitions.store import NewVersion, PostgresStore, Store
from papaia_data.me.store import (
    Answer,
    Attempt,
    KeyInUse,
    KeyReused,
    MeStore,
    PostgresMeStore,
    Stale,
)

type AddProject = Callable[[str, str, str], Awaitable[None]]


@dataclass(frozen=True)
class Under:
    definitions: Store
    me: MeStore
    add_project: AddProject


type Scenario = Callable[[Under], Awaitable[None]]
type Runner = Callable[[Scenario], None]


def _memory(scenario: Scenario) -> None:
    definitions = MemoryStore()
    me = MemoryMeStore(definitions)

    async def add(owner: str, project_id: str, question: str) -> None:
        me.add_project(owner, project_id, question)

    asyncio.run(scenario(Under(definitions, me, add)))


def _postgres_runner() -> Runner:
    settings = _settings()

    def run(scenario: Scenario) -> None:
        async def main() -> None:
            await _reset(settings)
            definitions = PostgresStore(settings)
            await definitions.open()
            conn = await _connect(settings)

            async def add(owner: str, project_id: str, question: str) -> None:
                await conn.execute(
                    "INSERT INTO data.projects (id, owner_sub, title, question_text)"
                    " VALUES ($1, $2, 'Vorhaben', $3)",
                    project_id,
                    owner,
                    question,
                )

            try:
                await scenario(Under(definitions, PostgresMeStore(definitions), add))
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


def _uuid(name: str) -> str:
    return f"00000000-0000-4000-8000-{int(name.split('-')[1]):012d}"


def _attempt(sub: str = "anna", key: str = "k-1", fingerprint: str = "f-1") -> Attempt:
    # Key and fingerprint in the form the API hands over: a UUID and a SHA-256.
    return Attempt(sub, "PUT", "/api/v1/me/console", _uuid(key), fingerprint[-1] * 64)


def _erase_attempt(sub: str = "anna", key: str = "e-1") -> Attempt:
    return Attempt(sub, "POST", "/api/v1/me/data/projects/erase", _uuid(key), "0" * 64)


def _answer(number: int) -> Answer:
    return Answer(200, {"etag": f'"console-{number}"', "operation_id": f"op-{number}"})


async def _no_journal(_: Sequence[str]) -> int | None:
    return None


# --- settings and idempotency --------------------------------------------------


def test_a_group_starts_empty_and_replaces_on_the_current_version(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        me = under.me
        assert (await me.group("anna", "console")).version == 0
        answer = await me.replace_group(_attempt(), "console", 0, {"start_page": "x"}, _answer)
        assert answer == _answer(1)
        state = await me.group("anna", "console")
        assert (state.version, state.values) == (1, {"start_page": "x"})
        # Another person has a group of their own.
        assert (await me.group("bea", "console")).version == 0
        with pytest.raises(Stale) as stale:
            await me.replace_group(_attempt(key="k-2"), "console", 0, {}, _answer)
        assert stale.value.version == 1
        assert (await me.group("anna", "console")).values == {"start_page": "x"}

    using(scenario)


def test_a_remembered_answer_comes_back_for_the_same_key_and_body(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        me = under.me
        assert await me.remembered(_attempt()) is None
        await me.replace_group(_attempt(), "console", 0, {"start_page": "x"}, _answer)
        assert await me.remembered(_attempt()) == _answer(1)
        with pytest.raises(KeyReused):
            await me.remembered(_attempt(fingerprint="f-2"))
        # Same key of another person or on another route: another request.
        assert await me.remembered(_attempt(sub="bea")) is None
        assert await me.remembered(_erase_attempt(key="k-1")) is None
        # A second write under a stored key is refused, and nothing changes.
        with pytest.raises(KeyInUse):
            await me.replace_group(_attempt(), "console", 1, {"start_page": "y"}, _answer)
        assert (await me.group("anna", "console")).values == {"start_page": "x"}

    using(scenario)


# --- projects and definitions ---------------------------------------------------


async def _seed(under: Under) -> None:
    definitions = under.definitions
    await definitions.create("dataset", "auftraege", NewVersion(body(DATASET), "internal", "anna"))
    await definitions.create(
        "metric",
        "auftragswert",
        NewVersion(body(METRIC), "internal", "anna", (Ref("auftraege", 1),)),
    )
    await definitions.create("dataset", "lager", NewVersion(body(DATASET), "internal", "bea"))
    await under.add_project("anna", "anna-1", "Frage eins")
    await under.add_project("anna", "anna-2", "Frage zwei")
    await under.add_project("bea", "bea-1", "Frage drei")


def test_counts_and_own_data(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        await _seed(under)
        me = under.me
        anna = await me.counts("anna")
        assert (anna.projects, anna.definitions, anna.used_definitions) == (2, 1, 1)
        bea = await me.counts("bea")
        assert (bea.projects, bea.definitions, bea.used_definitions) == (1, 1, 0)
        assert [p.question_text for p in await me.projects("anna")] == ["Frage eins", "Frage zwei"]
        own = await me.own_definitions("anna")
        assert [(d.kind, d.id, d.latest_version, d.used) for d in own] == [
            ("dataset", "auftraege", 1, True),
            ("metric", "auftragswert", 1, False),
        ]
        assert own[1].content["aggregate"] == "sum"

    using(scenario)


def test_erase_deletes_own_projects_after_the_journal(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        await _seed(under)
        me = under.me
        journaled: list[list[str]] = []

        async def journal(ids: Sequence[str]) -> int | None:
            journaled.append(list(ids))
            return 7

        def answer(deleted: int) -> Answer:
            return Answer(200, {"deleted": deleted, "receipt_id": "r-1"})

        result = await me.erase_projects(_erase_attempt(), journal, answer)
        assert result == answer(2)
        assert journaled == [["anna-1", "anna-2"]]
        assert await me.projects("anna") == []
        assert [p.id for p in await me.projects("bea")] == ["bea-1"]
        assert await me.remembered(_erase_attempt()) == answer(2)
        # Definitions stay.
        assert (await me.counts("anna")).used_definitions == 1

    using(scenario)


def test_a_failing_journal_deletes_nothing(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        await _seed(under)

        async def journal(_: Sequence[str]) -> int | None:
            raise OSError("not writable")

        def answer(deleted: int) -> Answer:
            return Answer(200, {"deleted": deleted})

        with pytest.raises(OSError, match="not writable"):
            await under.me.erase_projects(_erase_attempt(), journal, answer)
        assert len(await under.me.projects("anna")) == 2
        assert await under.me.remembered(_erase_attempt()) is None

    using(scenario)


def test_erase_with_nothing_to_delete_gives_a_receipt(using: Runner) -> None:
    async def scenario(under: Under) -> None:
        result = await under.me.erase_projects(
            _erase_attempt(), _no_journal, lambda n: Answer(200, {"deleted": n})
        )
        assert result.body == {"deleted": 0}

    using(scenario)


# --- PostgreSQL only -------------------------------------------------------------


@pytest.mark.db
def test_the_applied_seq_of_the_journal_is_stored_with_the_deletion() -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        definitions = PostgresStore(settings)
        await definitions.open()
        conn: asyncpg.Connection = await _connect(settings)
        try:
            me = PostgresMeStore(definitions)
            await conn.execute(
                "INSERT INTO data.projects (id, owner_sub, title, question_text)"
                " VALUES ('p-1', 'anna', 'V', 'F')"
            )

            async def journal(_: Sequence[str]) -> int | None:
                return 5

            await me.erase_projects(_erase_attempt(), journal, lambda n: Answer(200, {"n": n}))
            seq = await conn.fetchval(
                "SELECT seq FROM data.erasure_applied WHERE module = 'papaia-data'"
            )
            assert seq == 5

            async def older(_: Sequence[str]) -> int | None:
                return 3

            await me.erase_projects(
                _erase_attempt(key="e-2"), older, lambda n: Answer(200, {"n": n})
            )
            # The applied seq only rises.
            assert await conn.fetchval("SELECT seq FROM data.erasure_applied") == 5
        finally:
            await conn.close()
            await definitions.close()

    asyncio.run(main())


@pytest.mark.db
def test_projects_refuse_a_malformed_row() -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        definitions = PostgresStore(settings)
        await definitions.open()
        conn: asyncpg.Connection = await _connect(settings)
        try:
            bad: list[tuple[str, Any]] = [
                ("id", "Groß"),
                ("question_text", "x" * 4001),
            ]
            for column, value in bad:
                values = {"id": "p-1", "question_text": "F", column: value}
                with pytest.raises(asyncpg.CheckViolationError):
                    await conn.execute(
                        "INSERT INTO data.projects (id, owner_sub, title, question_text)"
                        " VALUES ($1, 'anna', 'V', $2)",
                        values["id"],
                        values["question_text"],
                    )
        finally:
            await conn.close()
            await definitions.close()

    asyncio.run(main())
