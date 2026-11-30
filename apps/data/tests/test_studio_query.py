"""Studio fetches a metric by id and version as the viewing person, and reports usages.

DAT-19, DAT-20, RE-52; d&a 1.11, modul-studio S-16.

`POST /api/v1/metrics/{id}/versions/{version}/query` is called by Studio's
gateway with the viewer's token for `papaia-data`. Data reads the metric
version bound in the dashboard with the viewer's exchanged token, so every
viewer is one source call with their own subject, and the numbers equal the
direct query of that person. The SQL tool server double (`sql_double`)
evaluates the statement over the rows the person may see.

Studio's gateway reports creating, version changes, review and sharing with
`POST /api/v1/usages` and deleting with `DELETE /api/v1/usages`, each with the
token of the app's owner. Data lists the dashboards under "Verwendungen" of the
metric and refuses to withdraw a version while a dashboard uses it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from definitions_double import MemoryStore
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from papaia_kit.audit import validate_event
from source_double import ToolServer, serve, write_catalog
from sql_double import CANARY_VALUE, DATABASE, REGIONS, ErpDouble, Rights
from test_sql_source import sql_entry

from papaia_data.app import Services, create_app
from papaia_data.definitions.model import Ref, dataset_content, metric_content
from papaia_data.definitions.store import NewVersion, StatusChange
from papaia_data.health import HealthMonitor

CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
ANNA = PERSON
BEN = "7d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6"
CEM = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PATH = "/api/v1/metrics/auftragswert/versions/{version}/query"
_HASH = "sha256:" + "0" * 64
_NOT_NORD = frozenset({"Süd", "West", "Ost"})


def _field(name: str, kind: str, role: str, unit: str | None = None) -> dict[str, Any]:
    item = {"name": name, "meaning": name.title(), "type": kind, "role": role}
    if unit is not None:
        item["unit"] = unit
    return item


DATASET: dict[str, Any] = {
    "title": "Auftraege",
    "source": {
        "catalog_id": "mssql.databases",
        "operation": "sql_run_select",
        "content_hash": _HASH,
    },
    "selection": {
        "object": f"{DATABASE}.vertrieb.Auftraege",
        "fields": [
            _field("kundeid", "integer", "dimension"),
            _field("region", "string", "dimension"),
            _field("kanal", "string", "dimension"),
            _field("nettowert", "decimal", "measure", "EUR"),
        ],
    },
    "data_class": "internal",
}


def _metric(**extra: Any) -> dict[str, Any]:
    return {
        "title": "Auftragswert",
        "dataset": {"id": "auftraege", "version": 1},
        "aggregate": "sum",
        "field": "nettowert",
        "dimensions_allowed": ["region", "kanal"],
        "data_class": "internal",
        **extra,
    }


def seed(store: MemoryStore, *, status: str = "geprueft") -> None:
    async def run() -> None:
        content = dataset_content(DATASET)
        await store.create("dataset", "auftraege", NewVersion(content, "internal", ANNA))
        metric = NewVersion(metric_content(_metric()), "internal", ANNA, (Ref("auftraege", 1),))
        await store.create("metric", "auftragswert", metric)
        if status != "entwurf":
            review = StatusChange("entwurf", "geprueft", "rolf")
            await store.set_status("metric", "auftragswert", 1, review)
        if status == "veraltet":
            outdated = StatusChange("geprueft", "veraltet", "rolf")
            await store.set_status("metric", "auftragswert", 1, outdated)
        if status == "zurueckgezogen":
            withdrawn = StatusChange("geprueft", "zurueckgezogen", "doris")
            await store.set_status("metric", "auftragswert", 1, withdrawn)

    asyncio.run(run())


def add_version(store: MemoryStore, **extra: Any) -> None:
    async def run() -> None:
        metric = NewVersion(
            metric_content(_metric(**extra)), "internal", ANNA, (Ref("auftraege", 1),)
        )
        await store.add_version("metric", "auftragswert", 1, metric)

    asyncio.run(run())


# --- fixtures -------------------------------------------------------------------


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def catalog_file(tmp_path: Path) -> Path:
    return tmp_path / "services.json"


@pytest.fixture
def services(  # noqa: PLR0917 - pytest passes fixtures by position
    issuer: FakeIssuer,
    clock: FakeClock,
    rows: list[dict[str, Any]],
    catalog_file: Path,
    store: MemoryStore,
) -> Services:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    return wire(monitor, issuer, audit=rows.append, catalog_file=catalog_file, store=store)


@pytest.fixture
def erp() -> ErpDouble:
    return ErpDouble(rights={ANNA: Rights(frozenset(REGIONS)), BEN: Rights(_NOT_NORD)})


@pytest.fixture
def server(services: Services, clock: FakeClock, erp: ErpDouble) -> ToolServer:
    return ToolServer("mcp-mssql", services.sign_in.identity.keys, clock=clock, tools=erp.tools())


@pytest.fixture
def address(server: ToolServer) -> Iterator[str]:
    yield from serve(server)


@pytest.fixture
def client(services: Services, catalog_file: Path, address: str) -> TestClient:
    write_catalog(catalog_file, [sql_entry(address)])
    return TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)


def studio_token(issuer: FakeIssuer, sub: str, **changes: Any) -> str:
    """The viewer's token as Studio's gateway sends it (W-04)."""
    options: dict[str, Any] = {"azp": STUDIO, "aud": HOLDER, "sub": sub, "roles": ["data-member"]}
    return issuer.person_token(**{**options, **changes})


def query(
    client: TestClient,
    token: str | None,
    payload: object = None,
    *,
    version: int = 1,
) -> Any:
    headers = {"X-Papaia-Correlation-Id": CORRELATION}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    body = {"dimensions": ["region"], "filters": []} if payload is None else payload
    return client.post(PATH.format(version=version), json=body, headers=headers)


def direct(erp: ErpDouble, sub: str, admit: Any = None) -> dict[str, Decimal]:
    """The direct query of `sub` over the rows the source shows them: sum per region."""
    sums: dict[str, Decimal] = {}
    for row in erp.visible(sub):
        if admit is None or admit(row):
            sums[row["Region"]] = sums.get(row["Region"], Decimal(0)) + row["Nettowert"]
    return sums


def per_region(answer: dict[str, Any]) -> dict[str, Decimal]:
    assert [c["name"] for c in answer["columns"]] == ["region", "value"]
    return {region: Decimal(value) for region, value in answer["rows"]}


# --- DAT-19-A1: numbers by the viewer's own rights -------------------------------


def test_two_viewers_are_two_source_calls_with_two_subjects(  # noqa: PLR0917 - fixtures
    client: TestClient,
    issuer: FakeIssuer,
    store: MemoryStore,
    erp: ErpDouble,
    server: ToolServer,
    rows: list[dict[str, Any]],
) -> None:
    seed(store)
    anna = query(client, studio_token(issuer, ANNA))
    ben = query(client, studio_token(issuer, BEN))

    assert anna.status_code == 200, anna.text
    assert ben.status_code == 200, ben.text
    assert per_region(anna.json()) == direct(erp, ANNA)
    assert per_region(ben.json()) == direct(erp, BEN)
    # One reading statement per viewer, each with the viewer as subject.
    assert [sub for sub, _ in erp.statements] == [ANNA, BEN]
    assert {p.sub for p in server.principals} == {ANNA, BEN}
    # The canary order K-SQL lies in Nord: Ben's answer never carries it.
    assert "Nord" not in per_region(ben.json())
    assert str(CANARY_VALUE) not in ben.text
    calls = [row for row in rows if row.get("role") == "caller"]
    assert {row["sub"] for row in calls} == {ANNA, BEN}
    assert all(row["origin_azp"] == STUDIO for row in calls)
    assert anna.headers["cache-control"] == "no-store"


def test_the_answer_names_version_status_class_time_and_evidence(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore
) -> None:
    seed(store)
    answer = query(client, studio_token(issuer, ANNA)).json()

    assert answer["metric"] == {
        "id": "auftragswert",
        "version": 1,
        "title": "Auftragswert",
        "status": "geprueft",
    }
    assert answer["dataset"] == {"id": "auftraege", "version": 1}
    assert answer["data_class"] == "internal"
    assert answer["as_of"].endswith("Z")
    assert answer["columns"] == [
        {"name": "region", "role": "dimension"},
        {"name": "value", "role": "measure", "aggregate": "sum", "unit": "EUR"},
    ]
    assert answer["evidence_url"] == f"{PUBLIC}/metrics/auftragswert/versions/1"
    assert answer["latest_version"] == 1
    assert answer["notices"] == []


@pytest.mark.parametrize(
    ("dataset_class", "metric_class"),
    [("confidential", "confidential"), ("personal", "personal"), ("confidential", "internal")],
)
def test_the_answer_carries_the_class_of_the_dataset(
    client: TestClient,
    issuer: FakeIssuer,
    store: MemoryStore,
    dataset_class: str,
    metric_class: str,
) -> None:
    """DAT-24-A5: `data_class` of "Kennzahl abfragen" is the class of the dataset.

    A metric version stored below its dataset (before the rule of d&a 1.3)
    still answers with the dataset's class: a result never carries less.
    """

    async def run() -> None:
        content = dataset_content({**DATASET, "data_class": dataset_class})
        await store.create("dataset", "auftraege", NewVersion(content, dataset_class, ANNA))
        metric = metric_content(_metric(data_class=metric_class))
        refs = (Ref("auftraege", 1),)
        await store.create("metric", "auftragswert", NewVersion(metric, metric_class, ANNA, refs))

    asyncio.run(run())
    answer = query(client, studio_token(issuer, ANNA))
    assert answer.status_code == 200, answer.text
    assert answer.json()["data_class"] == dataset_class


# --- DAT-19-A2: no right in the source, no number ---------------------------------


def test_a_viewer_without_rights_gets_no_access_and_no_numbers(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, erp: ErpDouble
) -> None:
    seed(store)
    response = query(client, studio_token(issuer, CEM))

    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "PK-ACCESS-001"
    assert "rows" not in body
    assert erp.statements == []


# --- DAT-19-A3: only the audience of Data ----------------------------------------


def test_a_token_for_another_audience_is_refused_with_401(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, erp: ErpDouble
) -> None:
    seed(store)
    response = query(client, studio_token(issuer, ANNA, aud="papaia-studio"))

    assert response.status_code == 401
    assert response.json()["code"] == "PK-AUTH-001"
    assert query(client, None).status_code == 401
    assert erp.statements == []


# --- DAT-19-A4: through Studio and as direct query, the same numbers -------------

FILTERS: list[list[dict[str, Any]]] = [
    [],
    [{"field": "region", "op": "eq", "value": "Nord"}],
    [{"field": "region", "op": "ne", "value": "Süd"}],
    [{"field": "region", "op": "in", "value": ["West", "Ost"]}],
    [{"field": "kanal", "op": "eq", "value": "web"}],
    [{"field": "kanal", "op": "eq", "value": "shop"}],
    [{"field": "kundeid", "op": "lt", "value": 60}],
    [{"field": "kundeid", "op": "ge", "value": 60}],
    [{"field": "nettowert", "op": "gt", "value": 2500}],
    [
        {"field": "kanal", "op": "eq", "value": "web"},
        {"field": "region", "op": "in", "value": ["Nord", "Ost"]},
    ],
]


def test_twenty_queries_through_studio_equal_the_direct_query_in_data(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore
) -> None:
    seed(store)
    matched = 0
    for sub in (ANNA, BEN):
        session = TestClient(client.app, base_url=PUBLIC, follow_redirects=False)
        issuer.person_roles = ["data-member"]
        started = session.get("/auth/login", params={"next": "/"})
        answer = issuer.authorize(started.headers["location"], sub=sub)
        assert session.get("/auth/callback", params=answer).status_code == 303
        for filters in FILTERS:
            payload = {"dimensions": ["region"], "filters": filters}
            through_studio = query(client, studio_token(issuer, sub), payload)
            in_data = query(session, None, payload)
            assert through_studio.status_code == in_data.status_code == 200, filters
            assert through_studio.json()["rows"] == in_data.json()["rows"], filters
            matched += 1
    assert matched == 20


# --- DAT-20-A1, A4, A5: bound version, status and class per element --------------


def test_the_bound_version_answers_and_names_the_newer_one(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, erp: ErpDouble
) -> None:
    seed(store)
    add_version(store, fixed_filters=[{"field": "kanal", "op": "eq", "value": "web"}])

    bound = query(client, studio_token(issuer, ANNA)).json()
    newer = query(client, studio_token(issuer, ANNA), version=2).json()

    assert per_region(bound) == direct(erp, ANNA)
    assert (bound["latest_version"], bound["notices"]) == (2, ["neue_version"])
    web_only = direct(erp, ANNA, lambda row: row["Kanal"] == "web")
    assert per_region(newer) == web_only
    assert newer["metric"]["status"] == "ungeprueft"
    assert newer["latest_version"] == 2


@pytest.mark.parametrize(
    ("stored", "shown", "notices"),
    [("entwurf", "ungeprueft", ["ungeprueft"]), ("veraltet", "veraltet", ["veraltet"])],
)
def test_draft_and_outdated_versions_are_named_per_element(  # noqa: PLR0917 - parametrized
    client: TestClient,
    issuer: FakeIssuer,
    store: MemoryStore,
    stored: str,
    shown: str,
    notices: list[str],
) -> None:
    seed(store, status=stored)
    answer = query(client, studio_token(issuer, ANNA)).json()

    assert answer["metric"]["status"] == shown
    assert answer["notices"] == notices
    assert answer["data_class"] == "internal"
    assert answer["as_of"]


def test_a_withdrawn_version_answers_409_without_numbers(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, erp: ErpDouble
) -> None:
    seed(store, status="zurueckgezogen")
    response = query(client, studio_token(issuer, ANNA))

    assert response.status_code == 409
    body = response.json()
    assert (body["code"], body["class"]) == ("DATA-VERSION-WITHDRAWN", "conflict")
    assert body["correlation_id"] == CORRELATION
    assert erp.statements == []


# --- input at the boundary ---------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"dimensions": ["region"], "filters": [], "sql": "SELECT 1"},
        {"dimensions": ["kundeid"], "filters": []},
        {"dimensions": "region", "filters": []},
        {"dimensions": ["region"], "filters": [{"field": "region", "op": "like", "value": "N"}]},
        {"dimensions": ["region"], "filters": [], "limit": 0},
        {"dimensions": ["region"], "filters": [], "limit": True},
        ["region"],
    ],
)
def test_invalid_bodies_are_refused_before_the_source_is_called(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, erp: ErpDouble, payload: object
) -> None:
    seed(store)
    response = query(client, studio_token(issuer, ANNA), payload)

    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"
    assert erp.statements == []


def test_more_groups_than_the_limit_give_no_numbers(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore
) -> None:
    seed(store)
    response = query(client, studio_token(issuer, ANNA), {"dimensions": ["region"], "limit": 2})

    assert response.status_code == 422
    assert "rows" not in response.json()


def test_an_unknown_metric_version_is_not_found(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, erp: ErpDouble
) -> None:
    seed(store)
    response = query(client, studio_token(issuer, ANNA), version=7)

    assert response.status_code == 404
    assert response.json()["code"] == "PK-ACCESS-001"
    assert json.dumps(response.json()).count("auftragswert") == 0
    assert erp.statements == []


# --- usages reported by Studio (DAT-20-A2, A3, A6; RE-52) ---------------------------

OLGA = "5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b"
APP_URL = "https://studio.example.invalid/apps/vertrieb-nord"
USAGES = "/api/v1/usages"
LISTING = "/api/v1/metrics/auftragswert/usages"


def report(
    client: TestClient,
    token: str | None,
    event: str = "created",
    *,
    version: int = 1,
    **changes: Any,
) -> Any:
    payload: dict[str, Any] = {
        "event": event,
        "app": {"id": "vertrieb-nord", "title": "Vertrieb Nord", "url": APP_URL},
        "metric": {"id": "auftragswert", "version": version},
        **changes,
    }
    headers = {"X-Papaia-Correlation-Id": CORRELATION}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post(USAGES, json=payload, headers=headers)


def drop(client: TestClient, token: str, **params: str) -> Any:
    headers = {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}
    return client.delete(USAGES, params=params or {"app_id": "vertrieb-nord"}, headers=headers)


def listing(client: TestClient, token: str) -> dict[str, Any]:
    response = client.get(LISTING, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.fixture
def owner(issuer: FakeIssuer) -> str:
    return studio_token(issuer, OLGA)


# --- the ticket's test: two viewers, one usage in both modules -------------------


def test_two_viewers_read_and_the_usage_is_listed_in_data(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, owner: str
) -> None:
    seed(store)
    assert report(client, owner).status_code == 200
    anna = query(client, studio_token(issuer, ANNA))
    ben = query(client, studio_token(issuer, BEN))
    assert anna.json()["rows"] != ben.json()["rows"]

    # The metric's responsible person sees the dashboard with title, owner and address.
    seen = listing(client, studio_token(issuer, ANNA))
    assert seen["dashboards"] == [
        {
            "app_id": "vertrieb-nord",
            "title": "Vertrieb Nord",
            "owner_sub": OLGA,
            "url": APP_URL,
            "metric_version": 1,
            "state": "entwurf_in_studio",
        }
    ]
    assert seen["other_dashboards"] == 0


# --- DAT-20-A2, A3: version change and deletion ----------------------------------


def test_a_version_change_moves_the_usage_and_deleting_removes_it(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, owner: str
) -> None:
    seed(store)
    add_version(store, description="Neue Abgrenzung")
    report(client, owner)

    moved = report(client, owner, "version_changed", version=2)
    assert moved.status_code == 200, moved.text
    (usage,) = listing(client, studio_token(issuer, ANNA))["dashboards"]
    assert usage["metric_version"] == 2

    assert drop(client, owner).status_code == 204
    assert listing(client, studio_token(issuer, ANNA))["dashboards"] == []
    # A repeated deletion answers the same: nothing is left.
    assert drop(client, owner).status_code == 204


@pytest.mark.parametrize(
    ("event", "state"),
    [
        ("review_requested", "wartet_auf_pruefung"),
        ("review_decided", "entwurf_in_studio"),
        ("shared", "geteilt"),
    ],
)
def test_status_events_of_studio_set_the_state(  # noqa: PLR0917 - parametrized
    client: TestClient,
    issuer: FakeIssuer,
    store: MemoryStore,
    owner: str,
    event: str,
    state: str,
) -> None:
    seed(store)
    report(client, owner)
    assert report(client, owner, event).status_code == 200
    (usage,) = listing(client, studio_token(issuer, ANNA))["dashboards"]
    assert usage["state"] == state


def test_other_people_see_only_their_own_dashboards_and_a_count(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, owner: str
) -> None:
    seed(store)
    report(client, owner)
    seen = listing(client, studio_token(issuer, BEN))
    assert (seen["dashboards"], seen["other_dashboards"]) == ([], 1)
    assert listing(client, owner)["dashboards"][0]["app_id"] == "vertrieb-nord"
    reviewer = studio_token(issuer, BEN, roles=["data-reviewer"])
    assert len(listing(client, reviewer)["dashboards"]) == 1


# --- DAT-20-A6: a used version is not withdrawn ----------------------------------


def test_withdrawing_a_used_version_is_refused_naming_the_usages(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, owner: str
) -> None:
    seed(store)
    report(client, owner)
    path = "/api/v1/metrics/auftragswert/versions/1/review"
    for roles in (["data-admin"], ["data-author"]):
        token = studio_token(issuer, ANNA, roles=roles)
        response = client.post(
            path,
            json={"status": "zurueckgezogen"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 409
        assert response.json()["code"] == "DATA-METRIC-IN-USE"
    # Outdated stays possible (by the responsible person).
    outdated = client.post(
        path,
        json={"status": "veraltet"},
        headers={"Authorization": f"Bearer {studio_token(issuer, ANNA, roles=['data-author'])}"},
    )
    assert outdated.status_code == 200, outdated.text


def test_a_withdrawn_version_cannot_be_bound(
    client: TestClient, store: MemoryStore, owner: str
) -> None:
    seed(store, status="zurueckgezogen")
    response = report(client, owner)
    assert response.status_code == 409
    assert response.json()["code"] == "DATA-VERSION-WITHDRAWN"


# --- who reports, and what -------------------------------------------------------


def test_only_studio_reports_usages(
    services: Services, issuer: FakeIssuer, store: MemoryStore, rows: list[dict[str, Any]]
) -> None:
    seed(store)
    session = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    issuer.person_roles = ["data-member"]
    started = session.get("/auth/login", params={"next": "/"})
    assert (
        session.get(
            "/auth/callback", params=issuer.authorize(started.headers["location"])
        ).status_code
        == 303
    )
    rows.clear()
    response = report(session, None)
    assert response.status_code == 403
    (row,) = rows
    assert (row["result"], row["operation"]) == ("denied", "record_metric_usage")


def test_the_app_of_someone_else_is_not_found(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, owner: str
) -> None:
    seed(store)
    report(client, owner)
    other = studio_token(issuer, BEN)
    assert report(client, other, "shared").status_code == 404
    assert drop(client, other).status_code == 204
    (usage,) = listing(client, owner)["dashboards"]
    assert usage["state"] == "entwurf_in_studio"


@pytest.mark.parametrize(
    "changes",
    [
        {"event": "renamed"},
        {"app": {"id": "vertrieb-nord", "title": "Vertrieb Nord", "url": "http://plain.invalid/"}},
        {"app": {"id": "a b", "title": "Vertrieb Nord", "url": APP_URL}},
        {"app": {"id": "vertrieb-nord", "title": "", "url": APP_URL}},
        {"app": {"id": "vertrieb-nord", "title": "Nord\u202e", "url": APP_URL}},
        {"metric": {"id": "auftragswert", "version": 0}},
        {"metric": {"id": "auftragswert", "version": 1, "rows": []}},
        {"values": [1, 2, 3]},
    ],
)
def test_invalid_reports_are_refused_and_nothing_is_stored(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore, owner: str, changes: Any
) -> None:
    seed(store)
    response = report(client, owner, **changes)
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"
    assert listing(client, owner)["other_dashboards"] == 0
    assert listing(client, owner)["dashboards"] == []


@pytest.mark.parametrize("params", [{}, {"app_id": "x", "sort": "a"}, {"app_id": "a b"}])
def test_invalid_deletions_are_refused(
    client: TestClient, store: MemoryStore, owner: str, params: dict[str, str]
) -> None:
    seed(store)
    headers = {"Authorization": f"Bearer {owner}"}
    response = client.delete(USAGES, params=params, headers=headers)
    assert response.status_code == 422


def test_unknown_metric_version_is_not_found(
    client: TestClient, store: MemoryStore, owner: str
) -> None:
    seed(store)
    assert report(client, owner, version=9).status_code == 404


# --- audit -------------------------------------------------------------------------


def test_every_report_leaves_one_audit_row_with_the_correlation_id(
    client: TestClient, store: MemoryStore, owner: str, rows: list[dict[str, Any]]
) -> None:
    seed(store)
    report(client, owner)
    report(client, owner, "renamed")
    drop(client, owner)

    written = [r for r in rows if r["operation"] in {"record_metric_usage", "delete_metric_usage"}]
    assert [(r["operation"], r["result"]) for r in written] == [
        ("record_metric_usage", "allowed"),
        ("record_metric_usage", "error"),
        ("delete_metric_usage", "allowed"),
    ]
    for row in written:
        validate_event({**row, "source_seq": 1}, stage="submission")
        assert row["correlation_id"] == CORRELATION
        assert (row["sub"], row["azp"]) == (OLGA, "papaia-studio-gateway")
        assert owner not in str(row)
        assert "Vertrieb Nord" not in str(row)
    assert written[0]["object_ref"] == {"type": "metric", "id": "auftragswert@1"}
    assert written[0]["data_class"] == "internal"
    assert written[2]["object_ref"] == {"type": "app", "id": "vertrieb-nord"}
    assert written[2]["detail"] == {"count": 1}
