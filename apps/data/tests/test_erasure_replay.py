"""Erasure journal after a restore: replay, start check and the core's lifecycle actions.

Ticket test (PLT-66, BE-16, BE-16a, RE-65): a person deletes her project about a
metric; the database comes back from a backup taken before the deletion; the
module does not report ready until the journal is applied again, and the
restore's `erasure-replay` deletes the project again. The scenarios run against
the store double (`make test`) and against PostgreSQL (marker `db`,
`make test-db`); they drop and recreate the schema `data`.

Without a backup target (`PAPAIA_ERASURE_TARGET=none`) the same command applies
the local copy and reports on standard output what that copy was worth.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from definitions_double import MemoryStore
from me_double import MemoryMeStore
from papaia_kit.audit import validate_event
from papaia_kit.erasure import EpochState, ErasureJournal, ErasureKey, Kind
from test_definitions_store import _connect, _reset, _settings

from papaia_data.definitions.store import PostgresStore
from papaia_data.erasure import ErasureState, ForeignEntryError, project_of
from papaia_data.me.journal import JOURNAL_MODULE, KitJournal, project_ref
from papaia_data.me.store import Answer, Attempt, MeStore, PostgresMeStore

PERSON = "3f1c2b4a-5d6e-4f70-8a9b-0c1d2e3f4a5b"
CORRELATION = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
PROJECT = "0b9c6f1e-1"
QUESTION = "Wie hoch ist der Auftragswert je Region?"


@dataclass
class Under:
    store: Any
    add_project: Callable[[str, str], Awaitable[None]]
    snapshot: Callable[[], Awaitable[object]]
    restore: Callable[[object], Awaitable[None]]


type Scenario = Callable[[Under], Awaitable[None]]
type Runner = Callable[[Scenario], None]


def _memory(scenario: Scenario) -> None:
    me = MemoryMeStore(MemoryStore())

    async def add(owner: str, project_id: str) -> None:
        me.add_project(owner, project_id, QUESTION)

    async def snapshot() -> object:
        return dict(me.projects_by_id), me.applied_seq

    async def restore(state: object) -> None:
        projects, seq = state  # type: ignore[misc]
        me.projects_by_id = dict(projects)
        me.applied_seq = seq

    asyncio.run(scenario(Under(me, add, snapshot, restore)))


def _postgres(scenario: Scenario) -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        definitions = PostgresStore(settings)
        await definitions.open()
        owner: asyncpg.Connection = await _connect(settings)

        async def add(person: str, project_id: str) -> None:
            await owner.execute(
                "INSERT INTO data.projects (id, owner_sub, title, question_text)"
                " VALUES ($1, $2, 'Vorhaben', $3)",
                project_id,
                person,
                QUESTION,
            )

        async def snapshot() -> object:
            projects = await owner.fetch(
                "SELECT id, owner_sub, title, question_text FROM data.projects"
            )
            applied = await owner.fetch("SELECT module, seq FROM data.erasure_applied")
            return [tuple(r) for r in projects], [tuple(r) for r in applied]

        async def restore(state: object) -> None:
            projects, applied = state  # type: ignore[misc]
            async with owner.transaction():
                await owner.execute("DELETE FROM data.projects")
                await owner.execute("DELETE FROM data.erasure_applied")
                await owner.executemany(
                    "INSERT INTO data.projects (id, owner_sub, title, question_text)"
                    " VALUES ($1, $2, $3, $4)",
                    projects,
                )
                await owner.executemany(
                    "INSERT INTO data.erasure_applied (module, seq) VALUES ($1, $2)", applied
                )

        try:
            await scenario(Under(PostgresMeStore(definitions), add, snapshot, restore))
        finally:
            await owner.close()
            await definitions.close()

    asyncio.run(main())


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def using(request: pytest.FixtureRequest) -> Runner:
    return _postgres if request.param == "postgres" else _memory


@dataclass
class Place:
    journal: ErasureJournal
    target: Path
    local: Path
    rows: list[dict[str, Any]]


@pytest.fixture
def place(tmp_path: Path) -> Place:
    target = tmp_path / "backup" / "erasure-journal"
    local = tmp_path / "erasure"
    target.mkdir(parents=True)
    local.mkdir()
    rows: list[dict[str, Any]] = []
    journal = ErasureJournal(
        JOURNAL_MODULE,
        key=ErasureKey(bytes(range(32))),
        target_dir=target,
        local_dir=local,
        audit=rows.append,
        writer="papaia-data",
    )
    return Place(journal, target, local, rows)


async def _erase(store: MeStore, journal: ErasureJournal, key: str = "1") -> None:
    """The person's deletion as the module API runs it: journal first, then delete."""
    writer = KitJournal(journal)

    async def record(ids: Sequence[str]) -> int | None:
        seq = None
        for project_id in ids:
            seq = writer.record_erase(project_ref(project_id), PERSON, CORRELATION)
        return seq

    attempt = Attempt(
        PERSON,
        "POST",
        "/api/v1/me/data/projects/erase",
        f"00000000-0000-4000-8000-00000000000{key}",
        "0" * 64,
    )
    await store.erase_projects(attempt, record, lambda n: Answer(200, {"deleted": n}))


def _state(under: Under, place: Place) -> ErasureState:
    return ErasureState(place.journal, under.store, audit=place.rows.append)


def _events(rows: list[dict[str, Any]], event: str) -> list[dict[str, Any]]:
    return [row for row in rows if row["event"] == event]


# --- the ticket test ----------------------------------------------------------


def test_restore_reapplies_the_deletion_of_a_project_about_a_metric(
    using: Runner, place: Place
) -> None:
    async def scenario(under: Under) -> None:
        await under.add_project(PERSON, PROJECT)
        backup = await under.snapshot()
        await _erase(under.store, place.journal)
        assert await under.store.projects(PERSON) == []

        # The database comes back from the backup taken before the deletion.
        await under.restore(backup)
        assert [p.id for p in await under.store.projects(PERSON)] == [PROJECT]
        state = _state(under, place)
        check = await state.check()
        assert check.state is EpochState.BEHIND
        assert not state.gate.ready

        assert await state.replay("restore", CORRELATION) == 0
        assert await under.store.projects(PERSON) == []
        assert await under.store.erasure_seq() == 1
        assert (await state.check()).state is EpochState.CURRENT
        assert state.gate.ready
        (row,) = _events(place.rows, "erasure_replayed")
        assert row["result"] == "allowed"
        assert row["correlation_id"] == CORRELATION
        assert row["detail"]["count"] == 1
        # References and counts only: neither the project nor the question.
        assert PROJECT not in json.dumps(place.rows)
        assert QUESTION not in json.dumps(place.rows)

        # A second run finds nothing left to do.
        assert await state.replay("restore", CORRELATION) == 0
        assert _events(place.rows, "erasure_replayed")[-1]["detail"]["count"] == 0

    using(scenario)


def test_a_module_on_the_journal_is_ready_at_start(using: Runner, place: Place) -> None:
    async def scenario(under: Under) -> None:
        await under.add_project(PERSON, PROJECT)
        await _erase(under.store, place.journal)
        state = _state(under, place)
        assert (await state.check()).state is EpochState.CURRENT
        assert state.gate.ready

    using(scenario)


def test_the_core_start_gate_applies_the_journal_over_the_lifecycle_route(
    using: Runner, place: Place
) -> None:
    async def scenario(under: Under) -> None:
        await under.add_project(PERSON, PROJECT)
        backup = await under.snapshot()
        await _erase(under.store, place.journal)
        await under.restore(backup)
        state = _state(under, place)
        await state.check()
        assert not state.gate.ready

        response = await state.handle_lifecycle(
            b'{"action": "erasure-replay"}', caller="papaia-lifecycle", correlation_id=CORRELATION
        )
        assert response.status == 200
        assert response.body["applied"] == 1
        assert response.body["ready"] is True
        assert state.gate.ready
        assert await under.store.projects(PERSON) == []

        response = await state.handle_lifecycle(
            b'{"action": "post-restore"}', caller="papaia-lifecycle", correlation_id=CORRELATION
        )
        # Data holds no delegations: nothing to reset after a restore.
        assert (response.status, response.body["counts"]) == (200, {})

    using(scenario)


# --- no journal at a backup target ---------------------------------------------


def _without_target(place: Place) -> None:
    """The core keeps no journal: the folder it binds in is not there."""
    place.target.rename(place.target.with_name("away"))


def _reported(out: str) -> dict[str, Any]:
    """The one line the core reads from the standard output of the action."""
    (line,) = [line for line in out.splitlines() if line.startswith("{")]
    row: dict[str, Any] = json.loads(line)
    return row


def test_without_a_target_the_local_copy_is_applied_and_reported(
    using: Runner, place: Place, capsys: pytest.CaptureFixture[str]
) -> None:
    async def scenario(under: Under) -> None:
        await under.add_project(PERSON, PROJECT)
        backup = await under.snapshot()
        await _erase(under.store, place.journal)
        await under.restore(backup)
        _without_target(place)
        state = _state(under, place)
        capsys.readouterr()

        code = await state.replay("restore", CORRELATION, local_dir=place.local)

        assert code == 0
        assert await under.store.projects(PERSON) == []
        row = _reported(capsys.readouterr().out)
        assert (row["event"], row["result"]) == ("erasure_replayed", "allowed")
        assert row["correlation_id"] == CORRELATION
        detail = row["detail"]
        assert (detail["source"], detail["local_copy"]) == ("local_copy", "complete")
        assert detail["by_kind"] == {"erase": 1}
        assert detail["journal_behind"] is False
        # The audit format has no field for the two: the outbox row goes without.
        (audited,) = _events(place.rows, "erasure_replayed")
        assert {"source", "local_copy"}.isdisjoint(audited["detail"])
        validate_event({**audited, "source_seq": 1})
        # Data then starts on the local copy, provisionally.
        assert (await state.check()).state is EpochState.UNVERIFIED
        assert state.gate.ready

    using(scenario)


@pytest.mark.parametrize(
    ("lines", "applied", "copy"),
    [(0, 3, "missing"), (1, 3, "behind"), (2, 2, "complete"), (0, 0, "missing")],
)
def test_the_report_says_what_the_local_copy_was_worth(
    place: Place, capsys: pytest.CaptureFixture[str], lines: int, applied: int, copy: str
) -> None:
    me = MemoryMeStore(MemoryStore())
    me.add_project(PERSON, PROJECT, QUESTION)
    me.applied_seq = applied
    for number in range(lines):
        ref = project_ref(PROJECT if number == 0 else f"0b9c6f1e-{number + 1}")
        place.journal.record(Kind.ERASE, object_ref=ref, sub=PERSON, reason="user_request")
    _without_target(place)
    state = ErasureState(place.journal, me, audit=place.rows.append)

    assert asyncio.run(state.replay("rollback", CORRELATION, local_dir=place.local)) == 0

    detail = _reported(capsys.readouterr().out)["detail"]
    assert (detail["local_copy"], detail["source"]) == (copy, "local_copy")
    assert detail["count"] == lines
    assert detail["journal_behind"] is (applied > lines)
    # Every line of the copy is applied again, also one numbered below the stored
    # position (a journal that began anew); the position never goes back.
    assert (PROJECT in me.projects_by_id) is (lines == 0)
    assert me.applied_seq == max(applied, lines)


def test_a_damaged_local_copy_keeps_data_down(
    place: Place, capsys: pytest.CaptureFixture[str]
) -> None:
    me = MemoryMeStore(MemoryStore())
    (place.local / f"{JOURNAL_MODULE}.jsonl").write_text("not a line\n", encoding="utf-8")
    state = ErasureState(place.journal, me, audit=place.rows.append)

    assert asyncio.run(state.replay("restore", CORRELATION, local_dir=place.local)) == 1

    assert capsys.readouterr().out == ""
    (row,) = _events(place.rows, "erasure_replayed")
    assert row["result"] == "error"


# --- refusals -----------------------------------------------------------------


def test_the_lifecycle_route_serves_the_core_only(place: Place) -> None:
    me = MemoryMeStore(MemoryStore())
    state = ErasureState(place.journal, me, audit=place.rows.append)

    async def main() -> None:
        await state.check()
        refused = await state.handle_lifecycle(
            b'{"action": "erasure-replay"}', caller="papaia-studio", correlation_id=CORRELATION
        )
        assert refused.status == 403
        unsigned = await state.handle_lifecycle(
            b'{"action": "erasure-replay"}', caller=None, correlation_id=CORRELATION
        )
        assert unsigned.status == 403
        bad = await state.handle_lifecycle(
            b'{"action": "erasure-replay", "x": 1}',
            caller="papaia-lifecycle",
            correlation_id=CORRELATION,
        )
        assert bad.status == 400

    asyncio.run(main())
    rejected = _events(place.rows, "lifecycle_request_rejected")
    assert [row["result"] for row in rejected] == ["denied", "denied", "denied"]


def test_an_entry_data_did_not_write_stops_the_replay(place: Place) -> None:
    me = MemoryMeStore(MemoryStore())
    me.add_project(PERSON, PROJECT, QUESTION)
    place.journal.record(Kind.ERASE, object_ref="metric:umsatz", sub=PERSON, reason="user_request")
    state = ErasureState(place.journal, me, audit=place.rows.append)

    async def main() -> int:
        await state.check()
        return await state.replay("restore", CORRELATION)

    assert asyncio.run(main()) == 1
    # Nothing applied, the module stays behind its journal.
    assert me.applied_seq == 0
    assert not state.gate.ready
    (row,) = _events(place.rows, "erasure_replayed")
    assert (row["result"], row["error_code"]) == ("error", "PK-INTERNAL-001")


def test_the_replay_needs_the_backup_target(place: Place) -> None:
    me = MemoryMeStore(MemoryStore())
    place.target.rename(place.target.with_name("away"))
    state = ErasureState(place.journal, me, audit=place.rows.append)
    assert asyncio.run(state.replay("restore", CORRELATION)) == 1
    (row,) = _events(place.rows, "erasure_replayed")
    assert row["error_code"] == "PK-UPSTREAM-001"


@pytest.mark.parametrize("trigger", ["lifecycle", "later", ""])
def test_the_replay_takes_the_triggers_of_the_core_only(place: Place, trigger: str) -> None:
    state = ErasureState(place.journal, MemoryMeStore(MemoryStore()), audit=place.rows.append)
    assert asyncio.run(state.replay(trigger, CORRELATION)) == 2
    assert place.rows == []


def test_an_unreadable_database_is_never_ready(place: Place) -> None:
    class Broken(MemoryMeStore):
        async def erasure_seq(self) -> int:
            raise OSError("database down")

    state = ErasureState(place.journal, Broken(MemoryStore()), audit=place.rows.append)
    check = asyncio.run(state.check())
    assert check.state is EpochState.UNKNOWN
    assert not state.gate.ready


@pytest.mark.parametrize(
    ("kind", "ref", "expected"),
    [
        (Kind.ERASE, "project:0b9c6f1e-1", "0b9c6f1e-1"),
        (Kind.ERASE, "project:Groß", None),
        (Kind.ERASE, "metric:umsatz", None),
        (Kind.ERASE_SUBJECT, "project:0b9c6f1e-1", None),
        (Kind.DELIVERY, "project:0b9c6f1e-1", None),
    ],
)
def test_only_project_erasures_are_applied(kind: Kind, ref: str, expected: str | None) -> None:
    @dataclass
    class Entry:
        kind: Kind
        object_ref: str

    if expected is None:
        with pytest.raises(ForeignEntryError):
            project_of(Entry(kind, ref))  # type: ignore[arg-type]
    else:
        assert project_of(Entry(kind, ref)) == expected  # type: ignore[arg-type]
