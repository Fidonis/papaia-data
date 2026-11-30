"""Protection of the source systems: limits per source and person, lock per source.

d&a 1.7 (F-D07), governance GV-14; DAT-22-A1 to A5, PLT-66-A6 and A7 as far as
Data's first stage goes. Limits per source (rows, time, concurrent calls) and
per person (concurrent calls, calls per minute); a call beyond a limit gets
`rate_limited` (429) with a retry hint and never reaches the source. A locked
source refuses new calls at once and ends running ones well within 10 s;
other sources keep working. Changes of limits and locks apply without a
restart and leave one `papaia.audit/1` row each.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from limits_double import MemoryLimitStore
from papaia_kit.audit import validate_event
from source_double import ToolServer, entry, operation, serve, write_catalog
from starlette.requests import Request
from test_definitions_store import _reset, _settings

from papaia_data.app import Services, create_app
from papaia_data.authz import RULES, Caller
from papaia_data.definitions.store import PostgresStore
from papaia_data.health import HealthMonitor
from papaia_data.sources import SourceError
from papaia_data.sources.limit_store import LimitStore, PostgresLimitStore
from papaia_data.sources.protection import (
    DEFAULT_LIMITS,
    InvalidSetting,
    Limits,
    Protection,
    SourceLock,
    SourceSetting,
    lock_reason,
)

CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
ANNA = PERSON
BEN = "7d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6"
SEARCH = {"query": "invoices 2026"}
_LIST = next(rule for rule in RULES if rule.operation == "list_sources")
_NOW = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)


def _setting(**limits: int) -> SourceSetting:
    return SourceSetting(limits=Limits(**{**DEFAULT_LIMITS.to_dict(), **limits}))


def _locked(reason: str = "ERP maintenance") -> SourceSetting:
    return SourceSetting(lock=SourceLock(since=_NOW, reason=reason, by=ANNA))


# --- the limits themselves -------------------------------------------------------


def test_defaults_are_the_annex_values() -> None:
    assert Limits(max_rows=10_000, timeout_s=30, concurrent=4) == DEFAULT_LIMITS
    protection = Protection()
    assert protection.setting("paperless") == SourceSetting()
    assert (protection.person_concurrent, protection.person_per_minute) == (2, 60)


@pytest.mark.parametrize(
    "body",
    [
        {"max_rows": 0, "timeout_s": 30, "concurrent": 4},
        {"max_rows": 10_001, "timeout_s": 30, "concurrent": 4},
        {"max_rows": 100, "timeout_s": 31, "concurrent": 4},
        {"max_rows": 100, "timeout_s": 0, "concurrent": 4},
        {"max_rows": 100, "timeout_s": 30, "concurrent": 5},
        {"max_rows": 100, "timeout_s": 30, "concurrent": 0},
        {"max_rows": True, "timeout_s": 30, "concurrent": 4},
        {"max_rows": 1.5, "timeout_s": 30, "concurrent": 4},
        {"max_rows": "100", "timeout_s": 30, "concurrent": 4},
        {"max_rows": 100, "timeout_s": 30},
        {"max_rows": 100, "timeout_s": 30, "concurrent": 4, "bytes": 1},
    ],
)
def test_limits_outside_the_annex_or_with_unknown_fields_are_refused(body: dict[str, Any]) -> None:
    with pytest.raises(InvalidSetting):
        Limits.from_body(body)


@pytest.mark.parametrize("reason", ["", " ", "x" * 201, "line\nbreak", 7, None])
def test_lock_reason_is_a_short_line_of_text(reason: object) -> None:
    with pytest.raises(InvalidSetting):
        lock_reason(reason)
    assert lock_reason("  ERP maintenance ") == "ERP maintenance"


@pytest.mark.parametrize(
    ("concurrent", "per_minute"), [(0, 60), (5, 60), (2, 0), (2, 601), (True, 60)]
)
def test_person_limits_are_bounded(concurrent: int, per_minute: int) -> None:
    with pytest.raises(InvalidSetting):
        Protection(person_concurrent=concurrent, person_per_minute=per_minute)


# --- admission: rate_limited ------------------------------------------------------


def test_concurrent_calls_per_source_beyond_the_limit_are_rate_limited() -> None:
    protection = Protection()
    protection.apply("mssql", _setting(concurrent=2))
    first = protection.admit("mssql", "p1", CORRELATION)
    second = protection.admit("mssql", "p2", CORRELATION)
    with pytest.raises(SourceError) as refused:
        protection.admit("mssql", "p3", CORRELATION)
    assert (refused.value.error_class, refused.value.reason) == ("rate_limited", "source_busy")
    assert (refused.value.status, refused.value.code) == (429, "PK-RATE-001")
    assert refused.value.retry_after is not None and refused.value.retry_after > 0
    # Another source has its own limit.
    protection.admit("paperless", "p3", CORRELATION).release()
    first.release()
    protection.admit("mssql", "p3", CORRELATION).release()
    second.release()


def test_concurrent_calls_per_person_beyond_the_limit_are_rate_limited() -> None:
    protection = Protection(person_concurrent=2)
    held = [protection.admit(f"src{n}", ANNA, CORRELATION) for n in range(2)]
    with pytest.raises(SourceError) as refused:
        protection.admit("src2", ANNA, CORRELATION)
    assert (refused.value.error_class, refused.value.reason) == ("rate_limited", "person_busy")
    protection.admit("src2", BEN, CORRELATION).release()
    for permit in held:
        permit.release()
    protection.admit("src2", ANNA, CORRELATION).release()


def test_calls_per_person_and_minute_from_the_sixth_rate_limited_others_unaffected() -> None:
    """DAT-22-A3: limit 5 per person and minute, A sends 20, B is not affected."""
    clock = FakeClock()
    protection = Protection(person_per_minute=5, clock=clock)
    outcomes = []
    for _ in range(20):
        clock.now += 2.5
        try:
            protection.admit("mssql", ANNA, CORRELATION).release()
            outcomes.append("ok")
        except SourceError as refused:
            assert refused.error_class == "rate_limited"
            assert refused.reason == "person_rate"
            # The hint names the seconds until the oldest call leaves the minute.
            assert refused.retry_after is not None and 1 <= refused.retry_after <= 60
            outcomes.append("429")
    assert outcomes == ["ok"] * 5 + ["429"] * 15
    protection.admit("mssql", BEN, CORRELATION).release()
    # A minute after the first call it counts no more.
    clock.now += 60
    protection.admit("mssql", ANNA, CORRELATION).release()


def test_a_refused_admission_holds_nothing() -> None:
    protection = Protection(person_per_minute=2)
    protection.apply("mssql", _setting(concurrent=1))
    held = protection.admit("mssql", ANNA, CORRELATION)
    with pytest.raises(SourceError):
        protection.admit("mssql", BEN, CORRELATION)
    held.release()
    # Ben's refused call neither counted for his minute nor kept a place.
    protection.admit("mssql", BEN, CORRELATION).release()
    protection.admit("mssql", BEN, CORRELATION).release()
    assert protection.running("mssql") == 0


# --- lock per source ---------------------------------------------------------------


def test_locked_source_refuses_new_calls_others_continue_and_unlock_restores() -> None:
    protection = Protection()
    protection.apply("mssql", _locked())
    with pytest.raises(SourceError) as refused:
        protection.admit("mssql", ANNA, CORRELATION)
    assert (refused.value.error_class, refused.value.reason) == (
        "upstream_unavailable",
        "source_locked",
    )
    assert refused.value.status == 503
    protection.admit("paperless", ANNA, CORRELATION).release()
    protection.apply("mssql", SourceSetting())
    protection.admit("mssql", ANNA, CORRELATION).release()


def test_lock_aborts_running_calls_of_that_source_only() -> None:
    protection = Protection()
    running = protection.admit("mssql", ANNA, CORRELATION)
    other = protection.admit("paperless", BEN, CORRELATION)
    assert protection.apply("mssql", _locked()) == 1
    assert running.abort.triggered
    assert not other.abort.triggered
    running.release()
    other.release()


# --- through the gateway, against a slow tool server -------------------------------


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def catalog_file(tmp_path: Path) -> Path:
    return tmp_path / "services.json"


@pytest.fixture
def limit_store() -> MemoryLimitStore:
    return MemoryLimitStore()


@pytest.fixture
def services(
    issuer: FakeIssuer,
    clock: FakeClock,
    rows: list[dict[str, Any]],
    catalog_file: Path,
    limit_store: MemoryLimitStore,
) -> Services:
    async def up() -> bool:
        return True

    return wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        audit=rows.append,
        catalog_file=catalog_file,
        limits=limit_store,
    )


@pytest.fixture
def mssql(services: Services, clock: FakeClock) -> ToolServer:
    return ToolServer("mcp-mssql", services.sign_in.identity.keys, clock=clock)


@pytest.fixture
def paperless(services: Services, clock: FakeClock) -> ToolServer:
    return ToolServer("mcp-paperless", services.sign_in.identity.keys, clock=clock)


@pytest.fixture
def addresses(mssql: ToolServer, paperless: ToolServer) -> Iterator[tuple[str, str]]:
    first, second = serve(mssql), serve(paperless)
    try:
        yield next(first), next(second)
    finally:
        first.close()
        second.close()


@pytest.fixture
def catalog(catalog_file: Path, addresses: tuple[str, str]) -> Path:
    write_catalog(
        catalog_file,
        [
            entry("mssql", "mcp-mssql", addresses[0], [operation("search_documents")]),
            entry("paperless", "mcp-paperless", addresses[1], [operation("search_documents")]),
        ],
    )
    return catalog_file


def _request(headers: dict[str, str]) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/sources",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    return Request(scope)


def _caller(services: Services, issuer: FakeIssuer, sub: str = ANNA) -> Caller:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, sub=sub, roles=["data-member"])
    headers = {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}
    return services.access.check(_request(headers), _LIST)


def _source_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    calls = [row for row in rows if row.get("role") == "caller"]
    for row in calls:
        validate_event({**row, "source_seq": 1}, stage="submission")
    return calls


def test_call_beyond_the_time_limit_is_ended_with_an_error_code(
    services: Services, issuer: FakeIssuer, mssql: ToolServer, catalog: Path
) -> None:
    """DAT-22-A1: a slow source is cut off at the time limit (tolerance 2 s)."""
    services.sources.protection.apply("mssql", _setting(timeout_s=1))
    mssql.delay = 4.0
    caller = _caller(services, issuer)
    started = time.monotonic()
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "mssql", "search_documents", SEARCH)
    took = time.monotonic() - started
    assert (refused.value.error_class, refused.value.reason) == (
        "upstream_unavailable",
        "source_timeout",
    )
    assert 1.0 <= took < 3.0
    # The source saw the caller hang up: the call there ends as well.
    deadline = time.monotonic() + 2
    while mssql.ended == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert mssql.ended == 1


def test_never_more_than_the_limit_active_at_the_source(
    services: Services,
    issuer: FakeIssuer,
    mssql: ToolServer,
    catalog: Path,
    rows: list[dict[str, Any]],
) -> None:
    """DAT-22-A2: ten persons at once, limit 2 per source; the rest gets 429 with a hint."""
    services.sources.protection.apply("mssql", _setting(concurrent=2))
    mssql.delay = 1.0
    callers = [_caller(services, issuer, sub=f"person-{n}") for n in range(10)]
    outcomes: list[object] = []
    barrier = threading.Barrier(10)

    def run(caller: Caller) -> None:
        barrier.wait()
        try:
            services.sources.call(caller, "mssql", "search_documents", SEARCH)
            outcomes.append("ok")
        except SourceError as refused:
            outcomes.append(refused)

    threads = [threading.Thread(target=run, args=(caller,)) for caller in callers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert mssql.peak <= 2
    refusals = [o for o in outcomes if isinstance(o, SourceError)]
    assert (outcomes.count("ok"), len(refusals)) == (2, 8)
    for refused in refusals:
        assert (refused.status, refused.reason) == (429, "source_busy")
        assert refused.retry_after is not None and refused.retry_after > 0
    # Refused calls never reached the source and are recorded as errors.
    assert len(mssql.calls) == outcomes.count("ok")
    recorded = _source_rows(rows)
    assert sorted(r["error_code"] or "" for r in recorded).count("PK-RATE-001") == len(refusals)


def test_lock_ends_running_call_within_ten_seconds_others_continue(
    services: Services,
    issuer: FakeIssuer,
    mssql: ToolServer,
    paperless: ToolServer,
    catalog: Path,
) -> None:
    """DAT-22-A4, PLT-66-A6: the switch stops running calls and refuses new ones."""
    mssql.delay = 20.0
    caller = _caller(services, issuer)
    outcome: list[SourceError] = []

    def run() -> None:
        try:
            services.sources.call(caller, "mssql", "search_documents", SEARCH)
        except SourceError as refused:
            outcome.append(refused)

    thread = threading.Thread(target=run)
    thread.start()
    deadline = time.monotonic() + 5
    while mssql.active == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert mssql.active == 1
    switched = time.monotonic()
    services.sources.protection.apply("mssql", _locked())
    thread.join(10)
    assert not thread.is_alive()
    assert time.monotonic() - switched < 10
    (refused,) = outcome
    assert (refused.error_class, refused.reason) == ("upstream_unavailable", "source_locked")
    with pytest.raises(SourceError) as again:
        services.sources.call(caller, "mssql", "search_documents", SEARCH)
    assert again.value.reason == "source_locked"
    # The lock does not touch another source; unlocking needs no restart.
    services.sources.call(caller, "paperless", "search_documents", SEARCH)
    services.sources.protection.apply("mssql", SourceSetting())
    mssql.delay = 0.0
    services.sources.call(caller, "mssql", "search_documents", SEARCH)


def test_result_above_the_row_limit_shows_no_number_and_rows_are_audited(
    services: Services,
    issuer: FakeIssuer,
    mssql: ToolServer,
    catalog: Path,
    rows: list[dict[str, Any]],
) -> None:
    services.sources.protection.apply("mssql", _setting(max_rows=3))
    assert services.sources.row_limit("mssql") == 3
    mssql.answer_rows = 3
    caller = _caller(services, issuer)
    result = services.sources.call(caller, "mssql", "search_documents", SEARCH)
    assert result.structured is not None
    mssql.answer_rows = 4
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "mssql", "search_documents", SEARCH)
    assert (refused.value.error_class, refused.value.reason) == (
        "invalid_input",
        "result_incomplete",
    )
    allowed, cut = _source_rows(rows)
    # PLT-66-A7: duration and row count per call, never a value.
    assert allowed["detail"]["rows"] == 3
    assert cut["detail"]["rows"] == 4
    assert cut["result"] == "error"
    for row in (allowed, cut):
        assert isinstance(row["detail"]["duration_ms"], int)


# --- administration: change without restart, with audit ----------------------------


@pytest.fixture
def client(services: Services) -> Iterator[TestClient]:
    with TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False) as client:
        yield client


def _headers(issuer: FakeIssuer, roles: list[str], sub: str = ANNA) -> dict[str, str]:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, sub=sub, roles=roles)
    return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}


def _admin_rows(rows: list[dict[str, Any]], operation: str) -> list[dict[str, Any]]:
    found = [r for r in rows if r.get("operation") == operation and r.get("role") == "server"]
    for row in found:
        validate_event({**row, "source_seq": 1}, stage="submission")
    return found


def test_admin_changes_row_limit_without_restart_and_it_is_audited(
    services: Services,
    issuer: FakeIssuer,
    client: TestClient,
    limit_store: MemoryLimitStore,
    rows: list[dict[str, Any]],
) -> None:
    """DAT-22-A5."""
    admin = _headers(issuer, ["data-admin"])
    body = {"max_rows": 500, "timeout_s": 20, "concurrent": 2}
    answer = client.put("/api/v1/sources/mssql/limits", json=body, headers=admin)
    assert answer.status_code == 200, answer.text
    shown = answer.json()
    assert shown["limits"] == body
    assert (shown["locked"], shown["changed_by"]) == (False, ANNA)
    assert answer.headers["Cache-Control"] == "no-store"
    assert services.sources.row_limit("mssql") == 500
    assert limit_store.saved["mssql"].limits == Limits(500, 20, 2)
    (row,) = _admin_rows(rows, "set_source_limits")
    assert (row["result"], row["effect"], row["sub"]) == ("allowed", "write", ANNA)
    assert row["object_ref"] == {"type": "source", "id": "mssql"}
    read = client.get("/api/v1/sources/mssql/protection", headers=admin)
    assert read.status_code == 200
    assert read.json()["limits"] == body


def test_admin_locks_and_unlocks_a_source_with_audit(
    services: Services,
    issuer: FakeIssuer,
    client: TestClient,
    limit_store: MemoryLimitStore,
    rows: list[dict[str, Any]],
) -> None:
    admin = _headers(issuer, ["data-admin"])
    locked = client.post(
        "/api/v1/sources/mssql/lock", json={"reason": "ERP maintenance"}, headers=admin
    )
    assert locked.status_code == 200, locked.text
    assert locked.json()["locked"] is True
    assert locked.json()["lock"]["reason"] == "ERP maintenance"
    with pytest.raises(SourceError):
        services.sources.protection.admit("mssql", BEN, CORRELATION)
    assert limit_store.saved["mssql"].lock is not None
    # The limits stay as they were.
    assert limit_store.saved["mssql"].limits == DEFAULT_LIMITS
    unlocked = client.post("/api/v1/sources/mssql/unlock", json={}, headers=admin)
    assert unlocked.status_code == 200
    assert unlocked.json()["locked"] is False
    services.sources.protection.admit("mssql", BEN, CORRELATION).release()
    (lock_row,) = _admin_rows(rows, "lock_source")
    (unlock_row,) = _admin_rows(rows, "unlock_source")
    assert lock_row["result"] == unlock_row["result"] == "allowed"
    # The reason is free text: it is stored, never written to the audit.
    assert "ERP maintenance" not in str(rows)


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("put", "/api/v1/sources/mssql/limits", {"max_rows": 10, "timeout_s": 1, "concurrent": 1}),
        ("post", "/api/v1/sources/mssql/lock", {"reason": "maintenance"}),
        ("post", "/api/v1/sources/mssql/unlock", {}),
        ("get", "/api/v1/sources/mssql/protection", None),
    ],
)
@pytest.mark.parametrize("role", ["data-member", "data-author", "data-reviewer"])
def test_only_data_admins_see_or_change_the_protection(
    *,
    services: Services,
    issuer: FakeIssuer,
    client: TestClient,
    limit_store: MemoryLimitStore,
    method: str,
    path: str,
    payload: object,
    role: str,
) -> None:
    kwargs: dict[str, Any] = {"headers": _headers(issuer, [role])}
    if payload is not None:
        kwargs["json"] = payload
    answer = getattr(client, method)(path, **kwargs)
    assert answer.status_code == 403
    assert limit_store.saved == {}
    assert services.sources.protection.setting("mssql") == SourceSetting()


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/v1/sources/mssql/limits", {"max_rows": 10, "timeout_s": 1}),
        ("/api/v1/sources/mssql/limits", {"max_rows": 10, "timeout_s": 1, "concurrent": 9}),
        ("/api/v1/sources/mssql/limits", ["max_rows"]),
        ("/api/v1/sources/MSSQL/limits", {"max_rows": 10, "timeout_s": 1, "concurrent": 1}),
        ("/api/v1/sources/mssql/lock", {}),
        ("/api/v1/sources/mssql/lock", {"reason": "x", "until": "tomorrow"}),
        ("/api/v1/sources/mssql/unlock", {"reason": "done"}),
    ],
)
def test_invalid_changes_are_refused_with_audit_and_change_nothing(
    *,
    services: Services,
    issuer: FakeIssuer,
    client: TestClient,
    limit_store: MemoryLimitStore,
    rows: list[dict[str, Any]],
    path: str,
    payload: object,
) -> None:
    send = client.put if path.endswith("/limits") else client.post
    answer = send(path, json=payload, headers=_headers(issuer, ["data-admin"]))
    assert answer.status_code == 422
    assert answer.json()["code"] == "PK-INPUT-001"
    assert limit_store.saved == {}
    (row,) = [r for r in rows if r.get("role") == "server" and r.get("effect") == "write"]
    assert (row["result"], row["error_code"]) == ("error", "PK-INPUT-001")


def test_a_change_that_cannot_be_stored_is_not_applied(
    services: Services,
    issuer: FakeIssuer,
    client: TestClient,
    limit_store: MemoryLimitStore,
    rows: list[dict[str, Any]],
) -> None:
    limit_store.fail = True
    answer = client.post(
        "/api/v1/sources/mssql/lock",
        json={"reason": "maintenance"},
        headers=_headers(issuer, ["data-admin"]),
    )
    assert answer.status_code == 500
    assert services.sources.protection.setting("mssql") == SourceSetting()
    (row,) = _admin_rows(rows, "lock_source")
    assert (row["result"], row["error_code"]) == ("error", "PK-INTERNAL-001")


def test_saved_settings_apply_at_start(
    issuer: FakeIssuer, clock: FakeClock, catalog_file: Path
) -> None:
    async def up() -> bool:
        return True

    saved = MemoryLimitStore({"mssql": _locked(), "paperless": _setting(max_rows=50)})
    services = wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        catalog_file=catalog_file,
        limits=saved,
    )
    with TestClient(create_app(services), base_url=PUBLIC):
        assert services.sources.row_limit("paperless") == 50
        with pytest.raises(SourceError):
            services.sources.protection.admit("mssql", ANNA, CORRELATION)


# --- storage: the same contract in memory and on PostgreSQL --------------------------


type Scenario = Callable[[LimitStore], Awaitable[None]]


def _on_postgres(scenario: Scenario) -> None:
    settings = _settings()

    async def main() -> None:
        await _reset(settings)
        definitions = PostgresStore(settings)
        await definitions.open()
        try:
            await scenario(PostgresLimitStore(definitions))
        finally:
            await definitions.close()

    asyncio.run(main())


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.db)])
def using(request: pytest.FixtureRequest) -> Callable[[Scenario], None]:
    if request.param == "postgres":
        return _on_postgres
    return lambda scenario: asyncio.run(scenario(MemoryLimitStore()))


def _changed(setting: SourceSetting) -> SourceSetting:
    return SourceSetting(setting.limits, setting.lock, ANNA, _NOW)


def test_store_keeps_one_setting_per_source_last_save_wins(
    using: Callable[[Scenario], None],
) -> None:
    async def scenario(store: LimitStore) -> None:
        assert await store.load() == {}
        await store.save("mssql", _changed(_setting(max_rows=5)))
        await store.save("paperless", _changed(_setting(timeout_s=10, concurrent=1)))
        await store.save("mssql", _changed(_locked()))
        assert await store.load() == {
            "mssql": _changed(_locked()),
            "paperless": _changed(_setting(timeout_s=10, concurrent=1)),
        }
        await store.save("mssql", _changed(SourceSetting()))
        assert (await store.load())["mssql"].lock is None

    using(scenario)


@pytest.mark.db
def test_database_refuses_limits_beyond_the_annex_and_half_locks() -> None:
    async def scenario(store: LimitStore) -> None:
        assert isinstance(store, PostgresLimitStore)
        pool = store._store.pool
        insert = (
            "INSERT INTO data.source_protection (catalog_id, max_rows, timeout_s, concurrent,"
            " locked_at, lock_reason, locked_by, changed_by, changed_at)"
            " VALUES ($1, $2, $3, $4, $5, $6, $7, 'anna', now())"
        )
        for values in (
            ("mssql", 10_001, 30, 4, None, None, None),
            ("mssql", 10, 31, 4, None, None, None),
            ("mssql", 10, 30, 5, None, None, None),
            ("MSSQL", 10, 30, 4, None, None, None),
            ("mssql", 10, 30, 4, _NOW, None, None),
            ("mssql", 10, 30, 4, _NOW, "x" * 201, ANNA),
        ):
            with pytest.raises(asyncpg.CheckViolationError):
                await pool.execute(insert, *values)
        with pytest.raises(ValueError, match="who changed it"):
            await store.save("mssql", _setting())

    _on_postgres(scenario)
