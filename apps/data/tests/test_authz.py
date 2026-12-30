"""Roles of Data and the server-side rights check of every route (DAT-08, PLT-14; d&a 1.2).

The role matrix is driven from the committed artifact `apps/data/role-matrix.json`:
every route of the application is either a declared public route or carries a
rule there, and every rule is called with every role, by bearer token and by
the session of Data's own interface.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from archive_double import ArchiveDouble, archive_operations, seed_counted_analysis
from audit_double import FakePool
from definitions_double import ANALYSIS, DATASET, METRIC, MemoryStore, body
from evidence_double import MemoryEvidence
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from identity_double import (
    HOLDER,
    PERSON,
    PUBLIC,
    SERVICE_ACCOUNT,
    STUDIO,
    UI,
    FakeClock,
    FakeIssuer,
    wire,
)
from me_double import MemoryMeStore
from papaia_kit.audit import validate_event
from source_double import ToolServer, entry, serve, write_catalog

from papaia_data import authz
from papaia_data.app import Services, create_app
from papaia_data.audit import Outbox
from papaia_data.definitions.model import Ref
from papaia_data.definitions.store import NewVersion, StatusChange
from papaia_data.health import HealthMonitor
from papaia_data.identity import SESSION_COOKIE
from papaia_data.sources.evidence import Evidence
from papaia_data.tasks.store import NewRequest
from papaia_data.ui import csrf_token

MATRIX_FILE = Path(__file__).resolve().parents[1] / "role-matrix.json"
ROLES = ("data-member", "data-author", "data-reviewer", "data-admin")
CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
# Request bodies of the writing routes; a route that writes needs its entry
# here, so the matrix calls it with a valid body (see test below). The forms of
# the kit frame also carry the session's CSRF token (added in `_call`).
EXAMPLES: dict[str, dict[str, Any]] = {
    "create_dataset": {"json": {"id": "neu", **DATASET}},
    "create_dataset_version": {"json": {"base_version": 1, **body(DATASET, title="Neu")}},
    "create_metric": {"json": {"id": "neu", **METRIC}},
    "create_metric_version": {"json": {"base_version": 1, **body(METRIC, title="Neu")}},
    "create_analysis": {"json": {"id": "neu", **ANALYSIS}},
    "create_analysis_version": {"json": {"base_version": 1, **body(ANALYSIS, chart="linie")}},
    "set_sidebar": {"data": {"sidebar": "collapsed"}},
    "open_appearance": {"data": {"appearance": "dark"}},
    "open_language": {"data": {"language": "en"}},
    "hand_over_analysis": {"json": {"version": 1}},
    "archive_analysis": {
        "json": {"version": 1, "target": "paperless", "title": "Nachweis", "confirmed": True}
    },
    "read_archive_targets": {"params": {"version": 1}},
    "read_export_offer": {"params": {"version": 1}},
    "export_analysis": {"params": {"version": 1}},
    # The seeded metric version is reviewed (by someone else): outdated is a
    # step every role of the route may take, as reviewer or responsible person.
    "review_metric": {"json": {"status": "veraltet"}},
    # The search of the catalog entry `data.metrics` needs its one parameter.
    "find_dataset": {"params": {"query": "Auftr"}},
    "set_source_limits": {"json": {"max_rows": 500, "timeout_s": 20, "concurrent": 2}},
    "lock_source": {"json": {"reason": "ERP maintenance"}},
    "unlock_source": {"json": {}},
    "query_metric": {"json": {"dimensions": ["region"], "filters": []}},
    # Without a model gateway in this wiring: the choice by hand, 200.
    "suggest_metric": {"json": {"question": "Auftragswert je Region"}},
    "record_metric_usage": {
        "json": {
            "event": "created",
            "app": {"id": "app-1", "title": "Vertrieb", "url": "https://studio.invalid/apps/app-1"},
            "metric": {"id": "auftragswert", "version": 1},
        }
    },
    "delete_metric_usage": {"params": {"app_id": "app-1"}},
    "request_metric": {"json": {"dataset_id": "auftraege"}},
    "refuse_metric_request": {"json": {"reason": "Nicht in dieser Quelle"}},
    "create_project": {"json": {"title": "Neu"}},
    "update_project": {"json": {"title": "Neu"}},
    "ask_question": {"data": {"question": ""}},
    "save_project": {"data": {"action": "manual"}},
    "request_build_right": {"data": {}},
    # A selection other than the evidence's: refused after the rights check,
    # before any call of a source (there is none in these tests).
    "read_evidence_sample": {"json": {"selection": {"query": "andere Auswahl"}}},
}
# Usages are reported by Studio's gateway only (d&a 1.11): a session of Data's
# own interface passes the role check and is refused in the route.
STUDIO_ONLY: frozenset[str] = frozenset({"record_metric_usage", "delete_metric_usage"})
# The query reads the source of the seeded dataset, which is not on the SQL
# way: past the check the route refuses the reading with 422 (d&a 1.11).
READS_SOURCE: frozenset[str] = frozenset({"query_metric"})
# Routes whose example is refused only after the rights check let the role
# through, with this status; the sample itself needs a source (test_reference_sources).
# The build request needs a project at the handover step; the seeded one is at
# the question, so the route refuses it after the check with an `error` row.
PAST_THE_CHECK: dict[str, int] = {"read_evidence_sample": 422, "request_build_right": 422}
EVIDENCE = "5b1d7c2e-8f3a-4b6c-9d0e-1f2a3b4c5d6e"
# A route whose roles allow different steps calls each role with its own body.
ROLE_EXAMPLES: dict[tuple[str, str | None], dict[str, Any]] = {
    ("review_metric", "data-admin"): {"json": {"status": "zurueckgezogen"}},
}
# Reads that hand data out of Data and leave one audit row each (d&a 1.14).
AUDITED_READS: frozenset[str] = frozenset({"export_analysis", "export_definitions"})
# Objects of the path parameters; `_seeded` stores them, the analysis as PERSON's.
PATH_VALUES = {
    "{dataset_id}": "auftraege",
    "{metric_id}": "auftragswert",
    "{analysis_id}": "nach-region",
    "{version}": "1",
    "{source_id}": "mssql",
    "{project_id}": "vorhaben-1",
    "{step}": "question",
    "{request_id}": "req-00000000000000a1",
    "{evidence_id}": EVIDENCE,
}
# The proof report reads and writes the archive: its routes run with an
# analysis over the archive and an archive double in the catalog.
ARCHIVE_OPERATIONS = frozenset(
    {"archive_analysis", "read_archive_targets", "read_export_offer", "export_analysis"}
)
ARCHIVE_ANALYSIS = "belege-nach-typ"


def _seeded() -> MemoryStore:
    store = MemoryStore()

    async def seed() -> None:
        await store.create("dataset", "auftraege", NewVersion(body(DATASET), "internal", PERSON))
        await store.create(
            "metric",
            "auftragswert",
            NewVersion(body(METRIC), "internal", PERSON, (Ref("auftraege", 1),)),
        )
        await store.set_status(
            "metric", "auftragswert", 1, StatusChange("entwurf", "geprueft", "rolf")
        )
        await store.create(
            "analysis",
            "nach-region",
            NewVersion(body(ANALYSIS), "internal", PERSON, (Ref("auftragswert", 1),)),
        )

    asyncio.run(seed())
    seed_counted_analysis(store, PERSON, ARCHIVE_ANALYSIS)
    return store


def _archive_rule(request: pytest.FixtureRequest) -> bool:
    callspec = getattr(request.node, "callspec", None)
    rule = callspec.params.get("rule") if callspec is not None else None
    return isinstance(rule, dict) and rule["operation"] in ARCHIVE_OPERATIONS


def _evidence() -> MemoryEvidence:
    """PERSON's evidence of an archive reading, for the evidence routes."""
    store = MemoryEvidence()
    asyncio.run(
        store.add(
            Evidence(
                id=EVIDENCE,
                sub=PERSON,
                kind="archive",
                catalog_id="paperless",
                entry_version="1.0.0",
                content_hash="sha256:" + "c" * 64,
                operations=("list_document_types", "search_documents"),
                invocations=({"tool": "list_document_types", "arguments": {}},),
                selection={"dimension": None, "filters": [], "query": None},
                executed_at=datetime(2026, 11, 23, 8, 0, tzinfo=UTC),
                rows_read=0,
                complete=True,
                correlation_id=CORRELATION,
            )
        )
    )
    return store


def _matrix() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(MATRIX_FILE.read_text(encoding="utf-8"))
    return data


def _rules() -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = _matrix()["routes"]
    return rules


def _rule_id(rule: dict[str, Any]) -> str:
    return f"{rule['method']} {rule['path']}"


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def catalog_file(request: pytest.FixtureRequest, tmp_path: Path) -> Path | None:
    return tmp_path / "services.json" if _archive_rule(request) else None


@pytest.fixture
def services(
    issuer: FakeIssuer, clock: FakeClock, rows: list[dict[str, Any]], catalog_file: Path | None
) -> Services:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    services = wire(
        monitor,
        issuer,
        audit=rows.append,
        store=_seeded(),
        catalog_file=catalog_file,
        evidence=_evidence(),
    )
    # PERSON's project, and Olga's open request on PERSON's dataset (PERSON receives it).
    assert isinstance(services.me, MemoryMeStore)
    services.me.add_project(PERSON, "vorhaben-1", "Frage")
    services.me.add_project("olga", "vorhaben-2", "Frage")
    new = NewRequest("vorhaben-2", "olga", None, "auftraege")
    asyncio.run(services.tasks.open_request("req-00000000000000a1", new))
    return services


@pytest.fixture
def client(services: Services, clock: FakeClock, catalog_file: Path | None) -> Iterator[TestClient]:
    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    if catalog_file is None:
        yield client
        return
    archive = ToolServer(
        "mcp-paperless", services.sign_in.identity.keys, clock=clock, answer=ArchiveDouble().answer
    )
    served = serve(archive)
    address = next(served)
    write_catalog(
        catalog_file, [entry("paperless", "mcp-paperless", address, archive_operations())]
    )
    yield client
    next(served, None)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}


def _call(
    client: TestClient, rule: dict[str, Any], headers: dict[str, str], role: str | None = None
) -> Any:
    path = rule["path"]
    if rule["operation"] in ARCHIVE_OPERATIONS:
        path = path.replace("{analysis_id}", ARCHIVE_ANALYSIS)
    for name, value in PATH_VALUES.items():
        path = path.replace(name, value)
    chosen = ROLE_EXAMPLES.get((rule["operation"], role), EXAMPLES.get(rule["operation"], {}))
    example = {k: dict(v) for k, v in chosen.items()}
    key = client.cookies.get(SESSION_COOKIE)
    if "data" in example and key and "Authorization" not in headers:
        example["data"]["pk_csrf"] = csrf_token(key)
    return client.request(rule["method"], path, headers=headers, **example)


def _studio_token(issuer: FakeIssuer, roles: list[str], **changes: Any) -> str:
    options: dict[str, Any] = {"azp": STUDIO, "aud": HOLDER, "roles": roles, **changes}
    return issuer.person_token(**options)


def _session_client(client: TestClient, issuer: FakeIssuer, roles: list[str] | None) -> TestClient:
    issuer.person_roles = roles
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    finished = client.get("/auth/callback", params=answer)
    assert finished.status_code == 303
    return client


def _passed_the_check(rule: dict[str, Any], response: Any) -> None:
    """The answer of a request the rights check let through."""
    if rule["operation"] in READS_SOURCE:
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "PK-INPUT-001"
    elif rule["operation"] in PAST_THE_CHECK:
        assert response.status_code == PAST_THE_CHECK[rule["operation"]], response.text
    else:
        assert response.status_code < 400, response.text


def _only_allowed_writes(rule: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """No row for an allowed read; exactly one `allowed` row for an allowed write.

    A write that calls a source also hands the rows of its source calls
    (`role: caller`, papaia_data.sources) to the sink; they are not rows of
    the route's check. An export hands data out of Data: like a write it
    leaves exactly one `allowed` row (d&a 1.14).
    """
    if rule["effect"] == "read" and rule["operation"] not in AUDITED_READS:
        assert rows == []
        return
    (row,) = [r for r in rows if r["role"] == "server"]
    if rule["operation"] in PAST_THE_CHECK:
        assert (row["result"], row["operation"], row["error_code"]) == (
            "error",
            rule["operation"],
            "PK-INPUT-001",
        )
        return
    assert (row["result"], row["operation"], row["effect"]) == (
        "allowed",
        rule["operation"],
        rule["effect"],
    )
    assert row["error_code"] is None


# --- the artifact ------------------------------------------------------------


def test_matrix_artifact_names_the_four_roles_of_the_manifest() -> None:
    matrix = _matrix()
    assert matrix["format"] == "papaia-data.role-matrix/1"
    assert matrix["audience"] == "papaia-data"
    assert tuple(matrix["roles"]) == ROLES == authz.ROLES


def test_matrix_artifact_is_the_matrix_the_service_enforces() -> None:
    assert authz.role_matrix() == _matrix()


def test_every_route_of_the_application_is_in_the_matrix(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    declared = (
        {_rule_id(r) for r in _rules()}
        | {_rule_id(r) for r in _matrix()["me_routes"]}
        | {_rule_id(r) for r in _matrix()["task_routes"]}
        | {f"{p['method']} {p['path']}" for p in _matrix()["public"]}
    )
    served = {
        f"{method} {route.path}"
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    assert served == declared
    # Only health and the sign-in flow go without the check; no API route.
    assert all(not p["path"].startswith("/api/") for p in _matrix()["public"])


def test_the_task_routes_name_their_three_callers_and_the_confined_clients() -> None:
    # Security 1.4 "Aufgabenquellen" (RE-71): Me, Flow's console and Studio read
    # the task routes; the console reads nothing else, Me only its module API.
    matrix = _matrix()
    callers = ["flow-console", "papaia-me", "papaia-studio-gateway"]
    assert [(r["path"], r["callers"]) for r in matrix["task_routes"]] == [
        ("/api/v1/me/tasks", callers),
        ("/api/v1/me/tasks/summary", callers),
    ]
    assert matrix["confined"]["flow-console"] == ["me_read_task_summary", "me_read_tasks"]
    assert set(matrix["confined"]["papaia-me"]) == {
        *(r.operation for r in authz.ME_RULES),
        "me_read_tasks",
        "me_read_task_summary",
    }


def test_the_module_api_for_the_personal_area_needs_a_person_and_no_role() -> None:
    # The person's own data stays reachable without a Data role (DAT-37, PLT-57);
    # test_me_api.py checks these routes with their own error bodies.
    me_routes = _matrix()["me_routes"]
    assert me_routes == [
        {"method": r.method, "path": r.path, "operation": r.operation, "effect": r.effect.value}
        for r in authz.ME_RULES
    ]
    assert all(r["path"].startswith("/api/v1/me") for r in me_routes)
    assert not {r["path"] for r in me_routes} & {r["path"] for r in _rules()}


def test_every_rule_admits_only_declared_roles_and_names_an_effect() -> None:
    for rule in _rules():
        assert rule["roles"], _rule_id(rule)
        assert set(rule["roles"]) <= set(ROLES), _rule_id(rule)
        assert rule["effect"] in {"read", "write", "send", "delete"}
        if rule["effect"] != "read":
            assert rule["operation"] in EXAMPLES, f"{_rule_id(rule)} needs a request example"


def test_an_api_route_without_a_rule_refuses_to_start(services: Services) -> None:
    app = create_app(services)

    @app.get("/api/v1/undeclared")
    def undeclared() -> dict[str, str]:
        return {}

    with pytest.raises(authz.UndeclaredRoute, match="/api/v1/undeclared"):
        authz.check_routes(app)


def test_a_declared_route_without_the_check_refuses_to_start(services: Services) -> None:
    rule = authz.RULES[0]
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_api_route(rule.path, lambda: {}, methods=[rule.method])
    with pytest.raises(authz.UndeclaredRoute, match="without the rights check"):
        authz.check_routes(app)


# --- 401 for every route (DAT-08-A1) ----------------------------------------


@pytest.mark.parametrize("rule", _rules(), ids=_rule_id)
def test_without_token_every_api_route_answers_401(
    client: TestClient, rule: dict[str, Any], rows: list[dict[str, Any]]
) -> None:
    response = _call(client, rule, {"X-Papaia-Correlation-Id": CORRELATION})
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "PK-AUTH-001"
    assert body["correlation_id"] == CORRELATION
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.headers["cache-control"] == "no-store"
    (row,) = rows
    assert (row["result"], row["correlation_id"]) == ("denied", CORRELATION)
    assert row["operation"] == rule["operation"]


@pytest.mark.parametrize("rule", _rules(), ids=_rule_id)
@pytest.mark.parametrize(
    "case",
    ["expired", "foreign_audience", "two_audiences", "foreign_azp", "malformed", "foreign_issuer"],
)
def test_invalid_bearer_tokens_answer_401(
    client: TestClient,
    issuer: FakeIssuer,
    rule: dict[str, Any],
    case: str,
    rows: list[dict[str, Any]],
) -> None:
    token = {
        "expired": lambda: _studio_token(issuer, list(ROLES), lifetime=-120),
        "foreign_audience": lambda: _studio_token(issuer, list(ROLES), aud="papaia-studio"),
        "two_audiences": lambda: _studio_token(issuer, list(ROLES), aud=[HOLDER, "flow"]),
        "foreign_azp": lambda: _studio_token(issuer, list(ROLES), azp="assist-gate"),
        "malformed": lambda: "not-a-token",
        "foreign_issuer": lambda: FakeIssuer(issuer.clock).person_token(
            azp=STUDIO, aud=HOLDER, roles=list(ROLES)
        ),
    }[case]()
    response = _call(client, rule, _bearer(token))
    assert response.status_code == 401
    assert response.json()["code"] == "PK-AUTH-001"
    (row,) = rows
    assert row["result"] == "denied"
    assert token not in json.dumps(row)


@pytest.mark.parametrize("rule", _rules(), ids=_rule_id)
def test_an_expired_session_answers_401(
    client: TestClient, issuer: FakeIssuer, clock: FakeClock, rule: dict[str, Any]
) -> None:
    _session_client(client, issuer, list(ROLES))
    before = _call(client, rule, {})
    if rule["operation"] in STUDIO_ONLY:
        assert before.status_code == 403
    else:
        _passed_the_check(rule, before)
    clock.now += 301
    response = _call(client, rule, {})
    assert response.status_code == 401
    assert response.json()["code"] == "PK-AUTH-001"


PAGES = [r for r in _rules() if r["method"] == "GET" and not r["path"].startswith("/api/")]


def _without_a_person(answer: Any, page: str | None) -> None:
    """The browser goes to the sign-in and back to `page`; a call without a page gets 401."""
    if page is None:
        assert answer.status_code == 401, answer.text
        assert answer.json()["code"] == "PK-AUTH-001"
        return
    assert answer.status_code == 303, (page, answer.text)
    target = urlsplit(answer.headers["location"])
    assert (target.path, parse_qs(target.query)) == ("/auth/login", {"next": [page]})


def test_without_a_session_pages_lead_to_the_sign_in_and_the_refusal_is_recorded(
    issuer: FakeIssuer, clock: FakeClock
) -> None:
    # Against the outbox itself: it refuses a row the audit schema does not take (#16).
    async def up() -> bool:
        return True

    pool = FakePool()
    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    services = wire(monitor, issuer, trail=Outbox(lambda: pool), store=_seeded())
    html = {"Accept": "text/html", "X-Papaia-Correlation-Id": CORRELATION}
    paths = [re.sub(r"\{[a-z_]+\}", "p-1", rule["path"]) for rule in PAGES]
    assert "/" in paths and "/ask" in paths
    with TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False) as client:

        def refused_everywhere() -> None:
            before = pool.last
            for path in paths:
                _without_a_person(client.get(path, headers=html), path)
            _without_a_person(client.get("/api/v1/session", headers=_bearer("no-token")), None)
            _without_a_person(client.get("/api/v1/datasets"), None)
            _without_a_person(client.post("/api/v1/suggest", json={"question": "x"}), None)
            events = pool.events()[before:]
            assert len(events) == len(paths) + 3
            for event in events:
                validate_event(event)
                assert (event["event"], event["result"]) == ("login_failed", "denied")
                assert event["error_code"] == "PK-AUTH-001"
                assert (event["sub"], event["identity_kind"], event["azp"]) == (None, None, None)
            assert [e["operation"] for e in events[: len(paths)]] == [r["operation"] for r in PAGES]

        refused_everywhere()
        _session_client(client, issuer, list(ROLES))
        assert client.get("/", headers=html).status_code == 200
        # The same after the session has ended.
        clock.now += 301
        refused_everywhere()


def test_a_refusal_of_a_known_caller_stays_an_operation(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    token = _studio_token(issuer, ["papaia-auditor"])
    assert client.get("/api/v1/session", headers=_bearer(token)).status_code == 403
    (row,) = rows
    assert (row["event"], row["result"], row["azp"]) == ("operation", "denied", STUDIO)
    assert row["sub"] and row["identity_kind"] == "person"


def test_health_routes_answer_without_token(client: TestClient) -> None:
    for path in ("/healthz", "/readyz"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


# --- the role matrix (DAT-08-A2) --------------------------------------------


@pytest.mark.parametrize("rule", _rules(), ids=_rule_id)
@pytest.mark.parametrize("role", [*ROLES, None], ids=[*ROLES, "no-data-role"])
def test_role_matrix_by_bearer_token(
    client: TestClient,
    issuer: FakeIssuer,
    rule: dict[str, Any],
    role: str | None,
    rows: list[dict[str, Any]],
) -> None:
    roles = [role] if role else ["papaia-auditor"]
    response = _call(client, rule, _bearer(_studio_token(issuer, roles)), role)
    if rule["effect"] == "send":
        # Sending runs in Data's own interface only: no client is released to
        # send with a token for papaia-data (RE-59).
        assert response.status_code == 403
        (row,) = rows
        assert (row["result"], row["azp"], row["operation"]) == (
            "denied",
            STUDIO,
            rule["operation"],
        )
    elif role in rule["roles"]:
        _passed_the_check(rule, response)
        _only_allowed_writes(rule, rows)
    else:
        assert response.status_code == 403
        assert response.json()["code"] == "PK-ACCESS-001"
        (row,) = rows
        assert (row["result"], row["sub"], row["azp"]) == ("denied", PERSON, STUDIO)


@pytest.mark.parametrize("rule", _rules(), ids=_rule_id)
@pytest.mark.parametrize("role", [*ROLES, None], ids=[*ROLES, "no-data-role"])
def test_role_matrix_by_session(
    client: TestClient,
    issuer: FakeIssuer,
    rule: dict[str, Any],
    role: str | None,
    rows: list[dict[str, Any]],
) -> None:
    _session_client(client, issuer, [role] if role else [])
    response = _call(client, rule, {"X-Papaia-Correlation-Id": CORRELATION}, role)
    if role in rule["roles"] and rule["operation"] in STUDIO_ONLY:
        assert response.status_code == 403
        (row,) = rows
        assert (row["result"], row["azp"], row["error_code"]) == ("denied", UI, "PK-ACCESS-001")
    elif role in rule["roles"]:
        _passed_the_check(rule, response)
        _only_allowed_writes(rule, rows)
    else:
        assert response.status_code == 403
        assert response.json()["code"] == "PK-ACCESS-001"
        (row,) = rows
        assert row["result"] == "denied"
        assert (row["sub"], row["azp"], row["identity_kind"]) == (PERSON, UI, "person")
        assert row["correlation_id"] == CORRELATION
        assert row["operation"] == rule["operation"]
        assert row["error_code"] == "PK-ACCESS-001"


@pytest.mark.parametrize("rule", _rules(), ids=_rule_id)
def test_a_service_account_token_is_refused(
    client: TestClient, issuer: FakeIssuer, rule: dict[str, Any], rows: list[dict[str, Any]]
) -> None:
    token = issuer.person_token(
        azp=SERVICE_ACCOUNT, aud=HOLDER, sid=None, sub="service-account-1", roles=list(ROLES)
    )
    response = _call(client, rule, _bearer(token))
    assert response.status_code == 403
    (row,) = rows
    assert (row["identity_kind"], row["service_account"]) == ("service", SERVICE_ACCOUNT)


def test_an_allowed_write_row_names_a_service_account_caller(
    services: Services, rows: list[dict[str, Any]]
) -> None:
    # Every rule refuses service accounts today; should one ever be allowed to
    # write, its row must name it as such, never as a person.
    caller = authz.Caller(
        sub="service-account-1",
        roles=frozenset(ROLES),
        azp=SERVICE_ACCOUNT,
        expires_at=0,
        correlation_id=CORRELATION,
        identity_kind="service",
        service_account=SERVICE_ACCOUNT,
        aud=HOLDER,
        origin_azp=SERVICE_ACCOUNT,
    )
    asyncio.run(services.access.record(caller, "set_sidebar"))
    (row,) = rows
    assert (row["result"], row["identity_kind"], row["service_account"]) == (
        "allowed",
        "service",
        SERVICE_ACCOUNT,
    )
    assert (row["aud"], row["origin_azp"]) == (HOLDER, SERVICE_ACCOUNT)


def test_the_scope_claim_grants_no_role(client: TestClient, issuer: FakeIssuer) -> None:
    token = _studio_token(issuer, [], scope="openid data-admin data-member aud-papaia-data")
    assert client.get("/api/v1/session", headers=_bearer(token)).status_code == 403


def test_realm_access_grants_no_role_to_a_bearer_token(
    client: TestClient, issuer: FakeIssuer
) -> None:
    # Only Data's own sign-in reads `realm_access`; the check chain reads the flat claim.
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, realm_access={"roles": list(ROLES)})
    assert client.get("/api/v1/session", headers=_bearer(token)).status_code == 403
    flat = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-member"])
    assert client.get("/api/v1/session", headers=_bearer(flat)).status_code == 200


def test_a_bearer_token_wins_over_a_session_cookie(client: TestClient, issuer: FakeIssuer) -> None:
    _session_client(client, issuer, list(ROLES))
    token = _studio_token(issuer, ["papaia-auditor"])
    assert client.get("/api/v1/session", headers=_bearer(token)).status_code == 403
    assert client.get("/api/v1/session", headers={"Authorization": "Basic x"}).status_code == 401


def test_session_answer_reports_the_lifetime_of_the_bearer_token(
    client: TestClient, issuer: FakeIssuer, clock: FakeClock
) -> None:
    token = _studio_token(issuer, ["data-member"])
    clock.now += 100
    response = client.get("/api/v1/session", headers=_bearer(token))
    assert response.json() == {"signed_in": True, "expires_in": 200}


def test_the_check_runs_before_input_validation(client: TestClient) -> None:
    response = client.get("/api/v1/session", params={"unexpected": "1"})
    assert response.status_code == 401


# --- person without a Data role (DAT-08-A4, PLT-14-A2) -----------------------


def test_person_without_data_role_gets_403_and_no_object_list(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _session_client(client, issuer, ["papaia-auditor"])
    response = client.get("/api/v1/session")
    assert response.status_code == 403
    # The error envelope only: no list of datasets, metrics or projects.
    assert set(response.json()) == {
        "type",
        "title",
        "status",
        "code",
        "class",
        "message",
        "hint",
        "correlation_id",
        "retryable",
    }


def test_person_without_data_role_gets_the_no_access_page_in_the_browser(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _session_client(client, issuer, None)
    response = client.get("/api/v1/session", headers={"Accept": "text/html,*/*;q=0.8"})
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in response.headers["content-security-policy"]
    page = response.text
    assert '<html lang="de">' in page
    # The page is in the kit frame; its content holds no object list.
    assert 'data-pk-zone="page-header"' in page
    assert "<title>Kein Zugang – Data – papaia</title>" in page
    main = page.split('<main id="pk-main"', 1)[1].split("</main>", 1)[0]
    assert "Sie haben keinen Zugang zu Data." in main
    assert "<ul" not in main and "<table" not in main


def test_removed_role_takes_effect_at_the_next_sign_in(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _session_client(client, issuer, ["data-member"])
    assert client.get("/api/v1/session").status_code == 200
    client.post("/auth/logout")
    _session_client(client, issuer, [])
    assert client.get("/api/v1/session").status_code == 403


@pytest.mark.parametrize(
    "roles",
    ["data-member", [1], ["data member"], ["x" * 70], ["data-member"] * 300],
    ids=["string", "number", "space", "long", "too-many"],
)
def test_a_malformed_roles_claim_creates_no_session(
    client: TestClient, issuer: FakeIssuer, roles: object
) -> None:
    issuer.person_roles = roles  # type: ignore[assignment]
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    response = client.get("/auth/callback", params=answer)
    assert response.status_code == 401
    assert client.get("/api/v1/session").status_code == 401


# --- audit and logs ----------------------------------------------------------


def test_denials_reach_the_log_sink_without_token(
    issuer: FakeIssuer, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    async def up() -> bool:
        return True

    services = wire(HealthMonitor(database=up, identity=up, clock=clock), issuer)
    client = TestClient(create_app(services), base_url=PUBLIC)
    token = _studio_token(issuer, ["papaia-auditor"])
    with caplog.at_level(logging.INFO, logger="papaia_data.audit"):
        assert client.get("/api/v1/session", headers=_bearer(token)).status_code == 403
    (record,) = [r for r in caplog.records if r.name == "papaia_data.audit"]
    row = json.loads(record.getMessage())
    assert row["format"] == "papaia.audit/1"
    assert row["writer"] == "papaia-data"
    assert row["correlation_id"] == CORRELATION
    assert token not in caplog.text


def test_allow_list_file_missing_refuses_every_bearer_token(tmp_path: Path) -> None:
    allowlist = authz.load_allowlist(tmp_path / "absent.json")
    assert allowlist.clients(HOLDER) == {}


def test_allow_list_file_malformed_releases_nobody(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "azp-allowlist.json"
    path.write_text('{"version": 1, "audiences": {}, "extra": 1}')
    with caplog.at_level("WARNING", logger="papaia_data.authz"):
        allowlist = authz.load_allowlist(path)
    assert allowlist.clients(HOLDER) == {}
    assert "allow list not usable" in caplog.text


def test_a_folder_at_the_path_of_the_list_releases_nobody_and_says_why(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Data #2: Docker made a folder where the file was bound; no restart loop."""
    path = tmp_path / "azp-allowlist.json"
    path.mkdir()
    with caplog.at_level("WARNING", logger="papaia_data.authz"):
        allowlist = authz.load_allowlist(path)
    assert allowlist.clients(HOLDER) == {}
    assert "mount the folder of the list" in caplog.text


def test_the_list_is_read_again_when_the_core_replaces_it(tmp_path: Path) -> None:
    """The realm sync writes the list after every change of the pairings; Data
    takes the new list without a restart and refuses all while it is gone."""
    path = tmp_path / "azp-allowlist.json"
    allowlist = authz.load_allowlist(path)
    assert allowlist.clients(HOLDER) == {}
    new = tmp_path / "next.json"
    new.write_text(json.dumps({"version": 1, "audiences": {HOLDER: {"papaia-me": ["read"]}}}))
    new.replace(path)
    assert set(allowlist.clients(HOLDER)) == {"papaia-me"}
    path.unlink()
    assert allowlist.clients(HOLDER) == {}


def test_a_replaced_list_that_releases_the_chain_holder_releases_nobody(tmp_path: Path) -> None:
    path = tmp_path / "azp-allowlist.json"
    path.write_text(json.dumps({"version": 1, "audiences": {HOLDER: {HOLDER: ["read"]}}}))
    assert authz.load_allowlist(path).clients(HOLDER) == {}


def test_allow_list_releasing_the_chain_holder_is_refused(
    issuer: FakeIssuer, clock: FakeClock
) -> None:
    allowlist = authz.AzpAllowList.from_dict(
        {"version": 1, "audiences": {HOLDER: {HOLDER: ["read"]}}}
    )

    async def up() -> bool:
        return True

    with pytest.raises(ValueError, match="chain holder"):
        wire(HealthMonitor(database=up, identity=up, clock=clock), issuer, allowlist=allowlist)
