"""The definition store: contract tests against the double and against PostgreSQL.

Every contract test runs twice: against `MemoryStore` (in `make test`) and
against `PostgresStore` on a real server (marker `db`, `make test-db`, which
starts a throwaway PostgreSQL and passes it in `DATA_TEST_DATABASE_URL`). The
tests marked `db` only also check the migrations and the triggers that keep
versions unchangeable. They drop and recreate the schema `data`: never point
`DATA_TEST_DATABASE_URL` at a database that matters.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote, urlsplit

import asyncpg
import pytest
from definitions_double import DATASET, METRIC, MemoryStore, body
from papaia_kit.errors import MODULE_PREFIXES, is_well_formed_code

from papaia_data.config import Settings
from papaia_data.db import migrate
from papaia_data.definitions.model import Ref
from papaia_data.definitions.store import (
    Conflict,
    DashboardUsage,
    Handover,
    InUse,
    NewVersion,
    PostgresStore,
    StatusChange,
    Store,
    UnknownObject,
    Withdrawn,
)

type Scenario = Callable[[Store], Awaitable[None]]
type Runner = Callable[[Scenario], None]

DSN_VARIABLE = "DATA_TEST_DATABASE_URL"


def _settings() -> Settings:
    dsn = os.environ.get(DSN_VARIABLE)
    if not dsn:
        pytest.fail(f"{DSN_VARIABLE} is not set; run the database tests with `make test-db`")
    parts = urlsplit(dsn)
    return Settings(
        db_host=parts.hostname or "",
        db_port=parts.port or 5432,
        db_name=parts.path.lstrip("/"),
        db_user=unquote(parts.username or ""),
        db_password=unquote(parts.password or ""),
        # Set by the store at every start, as in the service (DAT-25-A3).
        db_service_password=secrets.token_hex(16),
        identity_url="https://id.example.test/realms/papaia",
        public_url="https://data.example.test",
    )


async def _connect(settings: Settings) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password,
        database=settings.db_name,
    )


async def _reset(settings: Settings) -> None:
    conn = await _connect(settings)
    try:
        await conn.execute("DROP SCHEMA IF EXISTS data CASCADE")
    finally:
        await conn.close()


def _postgres_runner() -> Runner:
    settings = _settings()

    def run(scenario: Scenario) -> None:
        async def main() -> None:
            await _reset(settings)
            store = PostgresStore(settings)
            await store.open()
            try:
                await scenario(store)
            finally:
                await store.close()

        asyncio.run(main())

    return run


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def using(request: pytest.FixtureRequest) -> Runner:
    if request.param == "postgres":
        return _postgres_runner()
    return lambda scenario: asyncio.run(scenario(MemoryStore()))


def _dataset(sub: str = "anna", **changes: Any) -> NewVersion:
    return NewVersion(body(DATASET, **changes), "internal", sub)


def _metric(sub: str = "anna", **changes: Any) -> NewVersion:
    return NewVersion(body(METRIC, **changes), "internal", sub, (Ref("auftraege", 1),))


def _analysis(sub: str, metric_version: int = 1) -> NewVersion:
    content = {"title": "A", "metrics": [{"id": "auftragswert", "version": metric_version}]}
    return NewVersion(content, "internal", sub, (Ref("auftragswert", metric_version),))


# --- contract ------------------------------------------------------------------------


def test_create_gives_version_1_as_draft(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        created = await store.create("dataset", "auftraege", _dataset())
        assert (created.version, created.status, created.responsible_sub) == (1, "entwurf", "anna")
        assert created.created_at.tzinfo is not None
        assert abs((datetime.now(UTC) - created.created_at).total_seconds()) < 60
        assert await store.version("dataset", "auftraege", 1) == created
        with pytest.raises(Conflict):
            await store.create("dataset", "auftraege", _dataset("bea"))
        # Same id, other kind: a separate object.
        await store.create("metric", "auftraege", _metric())

    using(scenario)


def test_versions_increment_and_old_versions_stay(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        first = await store.create("metric", "auftragswert", _metric())
        second = await store.add_version("metric", "auftragswert", 1, _metric("bea", field="x"))
        assert (second.version, second.created_by, second.responsible_sub) == (2, "bea", "anna")
        assert await store.version("metric", "auftragswert", 1) == first
        history = await store.history("metric", "auftragswert")
        assert [v.version for v in history] == [1, 2]
        assert history[1].content["field"] == "x"
        assert await store.version("metric", "auftragswert", 3) is None
        assert await store.history("metric", "fehlt") == []

    using(scenario)


def test_a_stale_base_version_is_a_conflict(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        await store.create("metric", "auftragswert", _metric())
        await store.add_version("metric", "auftragswert", 1, _metric(description="netto"))
        with pytest.raises(Conflict):
            await store.add_version("metric", "auftragswert", 1, _metric(description="brutto"))
        with pytest.raises(UnknownObject):
            await store.add_version("metric", "fehlt", 1, _metric())
        history = await store.history("metric", "auftragswert")
        assert [v.content["description"] for v in history] == ["Summe der Auftragswerte", "netto"]

    using(scenario)


def test_two_saves_at_once_on_the_same_base_give_one_conflict(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        await store.create("metric", "auftragswert", _metric())
        results = await asyncio.gather(
            store.add_version("metric", "auftragswert", 1, _metric("anna", description="a")),
            store.add_version("metric", "auftragswert", 1, _metric("bea", description="b")),
            return_exceptions=True,
        )
        assert sorted(type(r).__name__ for r in results) == ["Conflict", "Version"]
        assert [v.version for v in await store.history("metric", "auftragswert")] == [1, 2]

    using(scenario)


def test_latest_lists_the_newest_version_per_object(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        await store.create("dataset", "kunden", _dataset("bea"))
        await store.add_version("dataset", "auftraege", 1, _dataset(title="Neu"))
        latest = await store.latest("dataset")
        assert [(v.id, v.version) for v in latest] == [("auftraege", 2), ("kunden", 1)]
        own = await store.latest("dataset", responsible="bea")
        assert [v.id for v in own] == ["kunden"]

    using(scenario)


def test_usages_name_own_analysis_versions_and_count_the_others(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        await store.create("metric", "auftragswert", _metric())
        await store.add_version("metric", "auftragswert", 1, _metric(description="v2"))
        await store.create("analysis", "nord", _analysis("anna"))
        await store.create("analysis", "sued", _analysis("bea"))
        await store.add_version("analysis", "sued", 1, _analysis("bea", metric_version=2))
        mine = await store.usages("auftragswert", responsible="bea")
        assert [(u.analysis_id, u.analysis_version, u.metric_version) for u in mine.own] == [
            ("sued", 1, 1),
            ("sued", 2, 2),
        ]
        assert mine.others == 1
        theirs = await store.usages("auftragswert", responsible="anna")
        assert [(u.analysis_id, u.analysis_version) for u in theirs.own] == [("nord", 1)]
        assert theirs.others == 2
        nobody = await store.usages("auftragswert", responsible="carla")
        assert (nobody.own, nobody.others) == ([], 3)
        missing = await store.usages("fehlt", responsible="anna")
        assert (missing.own, missing.others) == ([], 0)

    using(scenario)


def test_review_sets_status_person_and_time_of_one_version(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        first = await store.create("metric", "auftragswert", _metric())
        reviewed = await store.set_status(
            "metric", "auftragswert", 1, StatusChange("entwurf", "geprueft", "rolf")
        )
        assert (reviewed.status, reviewed.reviewed_by, reviewed.self_review) == (
            "geprueft",
            "rolf",
            False,
        )
        assert reviewed.reviewed_at is not None
        assert abs((datetime.now(UTC) - reviewed.reviewed_at).total_seconds()) < 60
        assert (reviewed.content, reviewed.created_by) == (first.content, first.created_by)
        assert await store.version("metric", "auftragswert", 1) == reviewed

        # DAT-03-A3: the next version starts as a draft, the reviewed one stays.
        second = await store.add_version("metric", "auftragswert", 1, _metric(description="neu"))
        assert (second.status, second.reviewed_by, second.reviewed_at) == ("entwurf", None, None)
        assert (await store.version("metric", "auftragswert", 1)) == reviewed

        # Outdated keeps the review on record.
        outdated = await store.set_status(
            "metric", "auftragswert", 1, StatusChange("geprueft", "veraltet", "anna")
        )
        assert (outdated.status, outdated.reviewed_by) == ("veraltet", "rolf")
        assert outdated.reviewed_at == reviewed.reviewed_at

    using(scenario)


def test_a_self_review_is_stored_as_such(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        await store.create("metric", "auftragswert", _metric())
        change = StatusChange("entwurf", "geprueft", "anna", self_review=True)
        reviewed = await store.set_status("metric", "auftragswert", 1, change)
        assert (reviewed.reviewed_by, reviewed.self_review) == ("anna", True)
        assert (await store.history("metric", "auftragswert"))[0].self_review is True

    using(scenario)


def test_a_status_change_on_a_stale_status_is_a_conflict(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        await store.create("metric", "auftragswert", _metric())
        review = StatusChange("entwurf", "geprueft", "rolf")
        await store.set_status("metric", "auftragswert", 1, review)
        with pytest.raises(Conflict):
            await store.set_status("metric", "auftragswert", 1, review)
        with pytest.raises(UnknownObject):
            await store.set_status("metric", "auftragswert", 2, review)
        with pytest.raises(UnknownObject):
            await store.set_status("metric", "fehlt", 1, review)
        current = await store.version("metric", "auftragswert", 1)
        assert current is not None
        assert (current.status, current.reviewed_by) == ("geprueft", "rolf")

    using(scenario)


def test_two_reviews_at_once_give_one_conflict(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await store.create("dataset", "auftraege", _dataset())
        await store.create("metric", "auftragswert", _metric())
        results = await asyncio.gather(
            store.set_status(
                "metric", "auftragswert", 1, StatusChange("entwurf", "geprueft", "rolf")
            ),
            store.set_status(
                "metric", "auftragswert", 1, StatusChange("entwurf", "zurueckgezogen", "doris")
            ),
            return_exceptions=True,
        )
        assert sorted(type(r).__name__ for r in results) == ["Conflict", "Version"]

    using(scenario)


# --- handovers (DAT-17, DAT-18) ---------------------------------------------------------

KEY = "7d0c1f6e-2a4b-4c8d-9e1f-3a5b7c9d1e2f"
DOCUMENT = {"contract_version": "papaia.data-handover/1", "analysis": {"id": "a", "version": 1}}


async def _with_analysis(store: Store) -> None:
    await store.create("dataset", "auftraege", _dataset())
    await store.create("metric", "auftragswert", _metric())
    await store.create("analysis", "a", _analysis("anna"))


def _handover(version: int = 1, key: str = KEY) -> Handover:
    return Handover("a", version, key, "anna", {**DOCUMENT, "idempotency_key": key})


def test_a_handover_is_opened_once_per_analysis_version(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await _with_analysis(store)
        assert await store.handover("a", 1) is None
        opened = await store.open_handover(_handover())
        assert (opened.state, opened.draft_url, opened.idempotency_key) == ("pending", None, KEY)
        # A second opening keeps the first object and its key.
        again = await store.open_handover(_handover(key="0e9d8c7b-6a5f-4e3d-8c1b-0a9f8e7d6c5b"))
        assert again == opened
        assert await store.handover("a", 1) == opened

    using(scenario)


def test_a_handover_is_settled_with_the_answer_of_studio(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await _with_analysis(store)
        await store.open_handover(_handover())
        refused = await store.settle_handover(
            "a", 1, "refused", draft_id=None, draft_url=None, studio_code="STUDIO-BUILD-001"
        )
        assert (refused.state, refused.studio_code) == ("refused", "STUDIO-BUILD-001")
        accepted = await store.settle_handover(
            "a", 1, "accepted", draft_id="d-1", draft_url="https://s.invalid/d", studio_code=None
        )
        assert (accepted.state, accepted.draft_id, accepted.studio_code) == (
            "accepted",
            "d-1",
            None,
        )
        assert accepted.document == refused.document
        assert await store.handovers("a") == [accepted]
        assert await store.handovers("b") == []
        with pytest.raises(UnknownObject):
            await store.settle_handover(
                "a", 2, "accepted", draft_id="d", draft_url="https://s.invalid/d", studio_code=None
            )

    using(scenario)


# --- usages in Studio dashboards (DAT-20, RE-52) -------------------------------------


def _usage(
    app: str = "app-1", version: int = 1, owner: str = "olga", state: str | None = None
) -> DashboardUsage:
    return DashboardUsage(
        app_id=app,
        metric_id="auftragswert",
        metric_version=version,
        owner_sub=owner,
        title="Vertrieb Nord",
        url=f"https://studio.example.invalid/apps/{app}",
        state=state,
    )


async def _with_two_metric_versions(store: Store) -> None:
    await store.create("dataset", "auftraege", _dataset())
    await store.create("metric", "auftragswert", _metric())
    await store.add_version("metric", "auftragswert", 1, _metric(description="v2"))


def test_a_usage_is_recorded_moved_to_a_new_version_and_dropped(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await _with_two_metric_versions(store)
        assert await store.dashboards("auftragswert") == []
        created = await store.record_usage(_usage(state="entwurf_in_studio"))
        assert (created.metric_version, created.state) == (1, "entwurf_in_studio")
        assert await store.dashboards("auftragswert") == [created]
        # A version change keeps the state; the usage now sits at version 2 (DAT-20-A2).
        moved = await store.record_usage(_usage(version=2))
        assert (moved.metric_version, moved.state) == (2, "entwurf_in_studio")
        shared = await store.record_usage(_usage(version=2, state="geteilt"))
        assert shared.state == "geteilt"
        assert await store.dashboards("auftragswert") == [shared]
        await store.record_usage(_usage(app="app-2", owner="bea", state="entwurf_in_studio"))
        assert [u.app_id for u in await store.dashboards("auftragswert")] == ["app-1", "app-2"]
        # Only the owner drops the usages of an app (DAT-20-A3).
        assert await store.drop_usages("app-1", owner="bea") == 0
        assert await store.drop_usages("app-1", owner="olga", metric_id="fehlt") == 0
        assert await store.drop_usages("app-1", owner="olga") == 1
        assert [u.app_id for u in await store.dashboards("auftragswert")] == ["app-2"]
        assert await store.dashboards("fehlt") == []

    using(scenario)


def test_a_usage_of_someone_elses_app_or_an_unknown_version_is_refused(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await _with_two_metric_versions(store)
        await store.record_usage(_usage(state="entwurf_in_studio"))
        with pytest.raises(UnknownObject):
            await store.record_usage(_usage(owner="bea", state="geteilt"))
        with pytest.raises(UnknownObject):
            await store.record_usage(_usage(version=3, state="entwurf_in_studio"))
        (kept,) = await store.dashboards("auftragswert")
        assert (kept.owner_sub, kept.state) == ("olga", "entwurf_in_studio")

    using(scenario)


def test_a_used_version_cannot_be_withdrawn_and_a_withdrawn_one_not_used(using: Runner) -> None:
    async def scenario(store: Store) -> None:
        await _with_two_metric_versions(store)
        await store.record_usage(_usage(state="entwurf_in_studio"))
        withdraw = StatusChange("entwurf", "zurueckgezogen", "doris")
        with pytest.raises(InUse):
            await store.set_status("metric", "auftragswert", 1, withdraw)
        kept = await store.version("metric", "auftragswert", 1)
        assert kept is not None
        assert kept.status == "entwurf"
        # The unused version 2 is withdrawn; nobody can bind it afterwards (DAT-20-A6).
        await store.set_status("metric", "auftragswert", 2, withdraw)
        with pytest.raises(Withdrawn):
            await store.record_usage(_usage(version=2))
        assert await store.drop_usages("app-1", owner="olga") == 1
        await store.set_status("metric", "auftragswert", 1, withdraw)

    using(scenario)


# --- migrations (files) ----------------------------------------------------------------


def test_shipped_migrations_are_numbered_without_gaps() -> None:
    names = [m.name for m in migrate.shipped()]
    assert names[:10] == [
        "0001_definitions.sql",
        "0002_review.sql",
        "0003_handovers.sql",
        "0004_me.sql",
        "0005_source_protection.sql",
        "0006_usages.sql",
        "0007_audit_outbox.sql",
        "0008_tasks.sql",
        "0009_evidence.sql",
        "0010_project_dialog.sql",
    ]
    assert names[10:11] == ["0011_module_codes.sql"]
    assert all(len(m.sha256) == 64 for m in migrate.shipped())


# --- PostgreSQL only -------------------------------------------------------------------


def _with_connection(check: Callable[[asyncpg.Connection], Awaitable[None]]) -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        conn = await _connect(settings)
        try:
            await check(conn)
        finally:
            await conn.close()

    asyncio.run(main())


@pytest.mark.db
def test_migrations_apply_once_and_record_their_digest() -> None:
    async def check(conn: asyncpg.Connection) -> None:
        shipped = migrate.shipped()
        assert await migrate.apply(conn) == [m.name for m in shipped]
        assert await migrate.apply(conn) == []
        rows = await conn.fetch("SELECT name, sha256 FROM data.schema_migrations ORDER BY name")
        assert [(r["name"], r["sha256"]) for r in rows] == [(m.name, m.sha256) for m in shipped]

    _with_connection(check)


@pytest.mark.db
def test_a_changed_or_unknown_migration_stops_the_start() -> None:
    async def check(conn: asyncpg.Connection) -> None:
        await migrate.apply(conn)
        first, *rest = migrate.shipped()
        changed = migrate.Migration(first.name, first.sql + "\n-- changed\n")
        with pytest.raises(migrate.MigrationError, match="changed after it was applied"):
            await migrate.apply(conn, [changed, *rest])
        with pytest.raises(migrate.MigrationError, match="does not ship"):
            await migrate.apply(conn, [])

    _with_connection(check)


@pytest.mark.db
def test_a_failing_migration_leaves_the_database_as_it_was() -> None:
    """DAT-32-A4: the start stops and no part of the newer schema stays behind."""

    async def check(conn: asyncpg.Connection) -> None:
        shipped = migrate.shipped()
        await migrate.apply(conn)
        await conn.execute(
            "INSERT INTO data.projects (id, owner_sub, title, question_text)"
            " VALUES ('p-1', 'anna', 'Vorhaben', 'Frage')"
        )
        number = len(shipped)
        newer = [
            *shipped,
            migrate.Migration(f"{number + 1:04d}_later.sql", "CREATE TABLE data.later (id int)"),
            # Fails on the existing row: a column without a value.
            migrate.Migration(
                f"{number + 2:04d}_broken.sql",
                "ALTER TABLE data.projects ADD COLUMN x int NOT NULL",
            ),
        ]
        with pytest.raises(asyncpg.NotNullViolationError):
            await migrate.apply(conn, newer)
        assert await conn.fetchval("SELECT to_regclass('data.later')") is None
        applied = await conn.fetchval("SELECT count(*) FROM data.schema_migrations")
        assert applied == number
        assert await conn.fetchval("SELECT count(*) FROM data.projects") == 1

    _with_connection(check)


@pytest.mark.db
def test_versions_are_unchangeable_except_for_the_review_status() -> None:
    async def check(conn: asyncpg.Connection) -> None:
        await migrate.apply(conn)
        await conn.execute(
            "INSERT INTO data.definitions (kind, id, responsible_sub, latest_version)"
            " VALUES ('dataset', 'auftraege', 'anna', 1)"
        )
        await conn.execute(
            "INSERT INTO data.definition_versions (kind, id, version, data_class, content,"
            " created_by) VALUES ('dataset', 'auftraege', 1, 'internal', '{}', 'anna')"
        )
        where = "WHERE kind = 'dataset' AND id = 'auftraege' AND version = 1"
        for statement in (
            f"UPDATE data.definition_versions SET content = '{{\"a\": 1}}' {where}",  # noqa: S608
            f"UPDATE data.definition_versions SET created_by = 'bea' {where}",  # noqa: S608
            f"DELETE FROM data.definition_versions {where}",  # noqa: S608
        ):
            with pytest.raises(asyncpg.RestrictViolationError):
                await conn.execute(statement)
        # A review needs the reviewer and the time (migration 0002).
        with pytest.raises(asyncpg.CheckViolationError):
            await _update(conn, "status = 'geprueft'")
        await _update(conn, "status = 'geprueft', reviewed_by = 'rolf', reviewed_at = now()")
        with pytest.raises(asyncpg.RestrictViolationError):
            await _update(conn, "status = 'egal'")
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO data.definitions (kind, id, responsible_sub, latest_version)"
                " VALUES ('dataset', 'Bad Id', 'anna', 1)"
            )

    _with_connection(check)


_ONE_VERSION = "WHERE kind = 'dataset' AND id = 'auftraege' AND version = 1"


async def _update(conn: asyncpg.Connection, assignments: str) -> None:
    """Change the seeded dataset version directly, past the store."""
    statement = f"UPDATE data.definition_versions SET {assignments} {_ONE_VERSION}"  # noqa: S608 - fixed test text
    await conn.execute(statement)


@pytest.mark.db
def test_the_database_holds_the_review_transitions() -> None:
    async def check(conn: asyncpg.Connection) -> None:
        await migrate.apply(conn)
        await conn.execute(
            "INSERT INTO data.definitions (kind, id, responsible_sub, latest_version)"
            " VALUES ('dataset', 'auftraege', 'anna', 1)"
        )
        await conn.execute(
            "INSERT INTO data.definition_versions (kind, id, version, data_class, content,"
            " created_by) VALUES ('dataset', 'auftraege', 1, 'internal', '{}', 'anna')"
        )
        # entwurf -> veraltet skips the review.
        with pytest.raises(asyncpg.RestrictViolationError):
            await _update(conn, "status = 'veraltet'")
        # A self review names the creator.
        with pytest.raises(asyncpg.CheckViolationError):
            await _update(
                conn,
                "status = 'geprueft', reviewed_by = 'rolf', reviewed_at = now(),"
                " self_review = true",
            )
        await _update(
            conn,
            "status = 'geprueft', reviewed_by = 'anna', reviewed_at = now(), self_review = true",
        )
        # The review is not rewritten afterwards, not even with the next status.
        for assignments in (
            "reviewed_by = 'bea'",
            "status = 'veraltet', self_review = false",
            "status = 'entwurf'",
        ):
            with pytest.raises(asyncpg.RestrictViolationError):
                await _update(conn, assignments)
        await _update(conn, "status = 'veraltet'")
        await _update(conn, "status = 'zurueckgezogen'")
        with pytest.raises(asyncpg.RestrictViolationError):
            await _update(conn, "status = 'geprueft'")

    _with_connection(check)


@pytest.mark.db
def test_references_are_unchangeable_and_point_to_stored_versions() -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        store = PostgresStore(settings)
        await store.open()
        try:
            await store.create("dataset", "auftraege", _dataset())
            await store.create("metric", "auftragswert", _metric())
            async with store.pool.acquire() as conn:
                with pytest.raises(asyncpg.RestrictViolationError):
                    await conn.execute("DELETE FROM data.definition_refs")
                with pytest.raises(asyncpg.ForeignKeyViolationError):
                    await store.create(
                        "metric",
                        "verwaist",
                        NewVersion(body(METRIC), "internal", "anna", (Ref("fehlt", 1),)),
                    )
        finally:
            await store.close()

    asyncio.run(main())


@pytest.mark.db
def test_a_handover_keeps_its_object_key_and_person() -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        store = PostgresStore(settings)
        await store.open()
        try:
            await _with_analysis(store)
            await store.open_handover(_handover())
            where = "WHERE analysis_id = 'a' AND analysis_version = 1"
            async with store.pool.acquire() as conn:
                for statement in (
                    f"UPDATE data.handovers SET object = '{{}}' {where}",  # noqa: S608
                    f"UPDATE data.handovers SET responsible_sub = 'bea' {where}",  # noqa: S608
                    "UPDATE data.handovers SET idempotency_key ="  # noqa: S608
                    f" '0e9d8c7b-6a5f-4e3d-8c1b-0a9f8e7d6c5b' {where}",
                ):
                    with pytest.raises(asyncpg.RestrictViolationError):
                        await conn.execute(statement)
                with pytest.raises(asyncpg.CheckViolationError):
                    await conn.execute(
                        f"UPDATE data.handovers SET draft_url = 'http://x' {where}"  # noqa: S608
                    )
                with pytest.raises(asyncpg.ForeignKeyViolationError):
                    other = "1f2e3d4c-5b6a-4978-8695-a4b3c2d1e0f9"
                    await store.open_handover(
                        Handover("fehlt", 1, other, "anna", {**DOCUMENT, "idempotency_key": other})
                    )
        finally:
            await store.close()

    asyncio.run(main())


@pytest.mark.db
def test_a_handover_keeps_every_code_the_kit_calls_well_formed() -> None:
    """The column check follows the kit's modules (0011): CONNECT and WORK, no CONNECTIONS."""
    settings = _settings()
    accepted = [f"{module}-HANDOVER-001" for module in MODULE_PREFIXES]
    assert all(is_well_formed_code(code) for code in accepted)
    assert not is_well_formed_code("CONNECTIONS-HANDOVER-001")

    async def main() -> None:
        await _reset(settings)
        store = PostgresStore(settings)
        await store.open()
        try:
            await _with_analysis(store)
            await store.open_handover(_handover())
            for code in accepted:
                refused = await store.settle_handover(
                    "a", 1, "refused", draft_id=None, draft_url=None, studio_code=code
                )
                assert refused.studio_code == code
            with pytest.raises(asyncpg.CheckViolationError):
                await store.settle_handover(
                    "a",
                    1,
                    "refused",
                    draft_id=None,
                    draft_url=None,
                    studio_code="CONNECTIONS-HANDOVER-001",
                )
        finally:
            await store.close()

    asyncio.run(main())


@pytest.mark.db
def test_a_usage_keeps_its_owner_and_names_a_stored_version() -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        store = PostgresStore(settings)
        await store.open()
        try:
            await _with_two_metric_versions(store)
            await store.record_usage(_usage(state="entwurf_in_studio"))
            where = "WHERE app_id = 'app-1'"
            async with store.pool.acquire() as conn:
                with pytest.raises(asyncpg.RestrictViolationError):
                    await conn.execute(f"UPDATE data.usages SET owner_sub = 'bea' {where}")  # noqa: S608
                for assignment in ("url = 'http://x'", "state = 'fertig'", "title = ''"):
                    with pytest.raises(asyncpg.CheckViolationError):
                        await conn.execute(f"UPDATE data.usages SET {assignment} {where}")  # noqa: S608
                with pytest.raises(asyncpg.ForeignKeyViolationError):
                    await conn.execute(f"UPDATE data.usages SET metric_version = 9 {where}")  # noqa: S608
        finally:
            await store.close()

    asyncio.run(main())
