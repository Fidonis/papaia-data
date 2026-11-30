"""Metrics as catalog building blocks (DAT-14; d&a 1.12, F-D12; architecture V-01, V-03).

The manifest entry `data.metrics` declares the read operations; these tests tie
the declaration to what the service serves: every declared operation has its
route with the rights check under the same name, its answer passes the declared
output schema, a person's read works and a token without a person as subject
is refused with 403 before the store is read (DAT-14-A5).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
import yaml
from definitions_double import DATASET, METRIC, MemoryStore, body
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, SERVICE_ACCOUNT, STUDIO, FakeClock, FakeIssuer
from identity_double import wire as wire_services
from jsonschema import Draft202012Validator

from papaia_data import authz
from papaia_data.app import Services, create_app
from papaia_data.definitions.model import Kind, Ref, Version
from papaia_data.definitions.store import NewVersion
from papaia_data.health import HealthMonitor

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / "deploy" / "papaia-addon" / "papaia-app.yaml"
ENTRY = "data.metrics"
CORRELATION = "7d1e2f3a-4b5c-4d6e-8f70-1a2b3c4d5e6f"
OTHER = "5a6b7c8d-9e0f-4a1b-8c2d-3e4f5a6b7c8d"


def _entry() -> dict[str, Any]:
    manifest = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    (entry,) = [e for e in manifest["exposes"] if e["id"] == ENTRY]
    return dict(entry)


def _operation(name: str) -> dict[str, Any]:
    (operation,) = [o for o in _entry()["operations"] if o["name"] == name]
    return dict(operation)


class CountingStore(MemoryStore):
    """The memory store that counts every read, to show a refusal reads nothing."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    async def latest(self, kind: Kind, *, responsible: str | None = None) -> list[Version]:
        self.reads += 1
        return await super().latest(kind, responsible=responsible)

    async def history(self, kind: Kind, object_id: str) -> list[Version]:
        self.reads += 1
        return await super().history(kind, object_id)


def _seeded() -> CountingStore:
    store = CountingStore()

    async def seed() -> None:
        await store.create("dataset", "auftraege", NewVersion(body(DATASET), "internal", PERSON))
        await store.add_version(
            "dataset",
            "auftraege",
            1,
            NewVersion(body(DATASET, synonyms=["Bestellungen", "Orders"]), "internal", PERSON),
        )
        other = body(DATASET, title="Reklamationen", synonyms=["Beschwerden"])
        await store.create("dataset", "reklamationen", NewVersion(other, "confidential", OTHER))
        await store.create(
            "metric",
            "auftragswert",
            NewVersion(body(METRIC), "internal", PERSON, (Ref("auftraege", 1),)),
        )
        count = body(METRIC, title="Anzahl Aufträge", aggregate="count", field=None)
        await store.create(
            "metric",
            "auftragsanzahl",
            NewVersion(count, "internal", PERSON, (Ref("auftraege", 1),)),
        )
        await store.add_version(
            "metric",
            "auftragsanzahl",
            1,
            NewVersion(
                body(count, dimensions_allowed=["region"]),
                "internal",
                PERSON,
                (Ref("auftraege", 1),),
            ),
        )
        await store.create("analysis", "nach-region", NewVersion({}, "internal", PERSON, ()))
        store.reads = 0

    asyncio.run(seed())
    return store


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def store() -> CountingStore:
    return _seeded()


@pytest.fixture
def services(
    issuer: FakeIssuer, clock: FakeClock, rows: list[dict[str, Any]], store: CountingStore
) -> Services:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    return wire_services(monitor, issuer, audit=rows.append, store=store)


@pytest.fixture
def client(services: Services) -> TestClient:
    return TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)


def _person(issuer: FakeIssuer, roles: list[str] | None = None) -> dict[str, str]:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=roles or ["data-member"])
    return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}


def _service_account(issuer: FakeIssuer) -> dict[str, str]:
    token = issuer.person_token(
        azp=SERVICE_ACCOUNT,
        aud=HOLDER,
        sid=None,
        sub="service-account-1",
        roles=list(authz.ROLES),
    )
    return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}


def _valid(operation: str, answer: object) -> None:
    schema = _operation(operation)["output_schema"]
    errors = sorted(Draft202012Validator(schema).iter_errors(answer), key=str)
    assert not errors, "\n".join(e.message for e in errors)


# --- the declaration --------------------------------------------------------


def test_the_entry_admits_persons_only_at_the_data_audience() -> None:
    entry = _entry()
    assert entry["kind"] == "rest"
    assert entry["identity"] == ["person"]
    assert entry["audience"] == authz.AUDIENCE == "papaia-data"
    assert entry["address"] == {"service": "data", "port": 8080}
    assert "service_accounts" not in entry


def test_every_operation_reads_and_names_schemas_and_a_data_class() -> None:
    operations = _entry()["operations"]
    assert [o["name"] for o in operations] == ["find_dataset", "list_metrics"]
    for operation in operations:
        assert (operation["effect"], operation["retry"]) == ("read", "safe")
        assert operation["rights_check"] == "server"
        assert operation["data_class_max"] == "internal"
        assert operation["input_schema"]["additionalProperties"] is False
        Draft202012Validator.check_schema(operation["input_schema"])
        Draft202012Validator.check_schema(operation["output_schema"])


def test_every_declared_operation_is_served_with_its_own_rule() -> None:
    rules = {rule.operation: rule for rule in authz.RULES if rule.catalog_id == ENTRY}
    for operation in _entry()["operations"]:
        rule = rules[operation["name"]]
        assert (rule.method, rule.path) == (operation["method"], operation["path"])
        assert rule.effect.value == operation["effect"]
        assert rule.catalog_id == ENTRY
        assert rule.roles == frozenset(authz.ROLES)


def test_the_catalog_routes_are_in_the_committed_role_matrix() -> None:
    routes = {(r["catalog_id"], r["operation"]): r for r in authz.role_matrix()["routes"]}
    assert routes[(ENTRY, "find_dataset")]["path"] == "/api/v1/catalog/datasets"
    assert routes[(ENTRY, "list_metrics")]["path"] == (
        "/api/v1/catalog/datasets/{dataset_id}/metrics"
    )
    # The same operation name in the console entry is another route.
    assert routes[(authz.CATALOG_ID, "list_metrics")]["path"] == "/api/v1/metrics"


# --- a person reads ------------------------------------------------------------


def test_a_person_finds_datasets_by_title_and_synonym(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    response = client.get(
        "/api/v1/catalog/datasets", params={"query": "orders"}, headers=_person(issuer)
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-papaia-correlation-id"] == CORRELATION
    answer = response.json()
    _valid("find_dataset", answer)
    # Latest version only; the synonym of version 2 is found case-insensitively.
    assert answer == {
        "datasets": [
            {"id": "auftraege", "version": 2, "title": "Aufträge", "data_class": "internal"}
        ],
        "truncated": False,
    }
    by_title = client.get(
        "/api/v1/catalog/datasets", params={"query": "REKLAMATION"}, headers=_person(issuer)
    ).json()
    assert [d["id"] for d in by_title["datasets"]] == ["reklamationen"]
    assert rows == []


def test_a_search_without_match_answers_an_empty_list(
    client: TestClient, issuer: FakeIssuer
) -> None:
    response = client.get(
        "/api/v1/catalog/datasets", params={"query": "Lagerbestand"}, headers=_person(issuer)
    )
    assert response.status_code == 200
    assert response.json() == {"datasets": [], "truncated": False}


def test_the_search_answers_at_most_fifty_datasets(
    client: TestClient, issuer: FakeIssuer, store: CountingStore
) -> None:
    async def many() -> None:
        for i in range(55):
            new = NewVersion(body(DATASET, title=f"Serie {i:02d}"), "internal", PERSON)
            await store.create("dataset", f"serie-{i:02d}", new)

    asyncio.run(many())
    answer = client.get(
        "/api/v1/catalog/datasets", params={"query": "serie"}, headers=_person(issuer)
    ).json()
    _valid("find_dataset", answer)
    assert len(answer["datasets"]) == 50
    assert answer["truncated"] is True
    assert answer["datasets"][0]["id"] == "serie-00"


def test_a_person_lists_the_metrics_of_a_dataset(client: TestClient, issuer: FakeIssuer) -> None:
    response = client.get("/api/v1/catalog/datasets/auftraege/metrics", headers=_person(issuer))
    assert response.status_code == 200, response.text
    answer = response.json()
    _valid("list_metrics", answer)
    assert answer == {
        "dataset_id": "auftraege",
        "metrics": [
            {
                "id": "auftragsanzahl",
                "version": 2,
                "title": "Anzahl Aufträge",
                "status": "entwurf",
                "dimensions": ["region"],
            },
            {
                "id": "auftragswert",
                "version": 1,
                "title": "Auftragswert",
                "status": "entwurf",
                "dimensions": ["region", "order_date"],
            },
        ],
    }


def test_a_dataset_without_metrics_lists_none(client: TestClient, issuer: FakeIssuer) -> None:
    response = client.get("/api/v1/catalog/datasets/reklamationen/metrics", headers=_person(issuer))
    assert response.status_code == 200
    assert response.json() == {"dataset_id": "reklamationen", "metrics": []}


def test_an_unknown_dataset_answers_404(client: TestClient, issuer: FakeIssuer) -> None:
    response = client.get("/api/v1/catalog/datasets/lager/metrics", headers=_person(issuer))
    assert response.status_code == 404
    assert response.json()["code"] == "PK-ACCESS-001"
    assert response.json()["correlation_id"] == CORRELATION


def test_the_session_of_data_s_own_interface_reads_as_well(
    client: TestClient, issuer: FakeIssuer
) -> None:
    started = client.get("/auth/login", params={"next": "/"})
    assert client.get("/auth/callback", params=issuer.authorize(started.headers["location"]))
    response = client.get("/api/v1/catalog/datasets", params={"query": "Auftr"})
    assert response.status_code == 200
    assert [d["id"] for d in response.json()["datasets"]] == ["auftraege"]


# --- service accounts are refused (DAT-14-A5, Ä-20) ---------------------------


@pytest.mark.parametrize(
    "call",
    [
        ("/api/v1/catalog/datasets", {"query": "Auftr"}, "find_dataset"),
        ("/api/v1/catalog/datasets/auftraege/metrics", {}, "list_metrics"),
    ],
    ids=["find_dataset", "list_metrics"],
)
def test_a_service_account_is_refused_before_anything_is_read(
    client: TestClient,
    issuer: FakeIssuer,
    store: CountingStore,
    rows: list[dict[str, Any]],
    call: tuple[str, dict[str, str], str],
) -> None:
    path, params, operation = call
    headers = _service_account(issuer)
    response = client.get(path, params=params, headers=headers)
    assert response.status_code == 403
    assert response.json()["code"] == "PK-ACCESS-001"
    assert response.json()["correlation_id"] == CORRELATION
    assert store.reads == 0
    (row,) = rows
    assert row["result"] == "denied"
    assert (row["identity_kind"], row["service_account"]) == ("service", SERVICE_ACCOUNT)
    assert (row["catalog_id"], row["operation"]) == (ENTRY, operation)
    assert row["correlation_id"] == CORRELATION
    assert headers["Authorization"].removeprefix("Bearer ") not in str(row)


def test_a_person_without_a_data_role_is_refused(
    client: TestClient, issuer: FakeIssuer, store: CountingStore, rows: list[dict[str, Any]]
) -> None:
    response = client.get(
        "/api/v1/catalog/datasets",
        params={"query": "Auftr"},
        headers=_person(issuer, ["papaia-auditor"]),
    )
    assert response.status_code == 403
    assert store.reads == 0
    (row,) = rows
    assert (row["catalog_id"], row["sub"]) == (ENTRY, PERSON)


# --- input at the boundary ------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        [],
        [("query", "")],
        [("query", "x" * 121)],
        [("query", " Auftr")],
        [("query", "Auf\x00tr")],
        [("query", "Auftr"), ("query", "Orders")],
        [("query", "Auftr"), ("limit", "5")],
    ],
    ids=["missing", "empty", "long", "padded", "control", "twice", "unknown"],
)
def test_a_malformed_search_answers_422_and_reads_nothing(
    client: TestClient, issuer: FakeIssuer, store: CountingStore, query: list[tuple[str, str]]
) -> None:
    response = client.get("/api/v1/catalog/datasets", params=query, headers=_person(issuer))
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"
    assert store.reads == 0


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/api/v1/catalog/datasets/Auftraege/metrics", {}),
        ("/api/v1/catalog/datasets/" + "a" * 65 + "/metrics", {}),
        ("/api/v1/catalog/datasets/auftraege/metrics", {"status": "geprueft"}),
    ],
    ids=["upper-case", "long", "query"],
)
def test_a_malformed_metric_listing_answers_422(
    client: TestClient,
    issuer: FakeIssuer,
    store: CountingStore,
    path: str,
    params: dict[str, str],
) -> None:
    response = client.get(path, params=params, headers=_person(issuer))
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"
    assert store.reads == 0
