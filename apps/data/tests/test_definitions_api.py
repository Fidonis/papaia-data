"""REST routes of datasets, metrics and analyses (DAT-02-A1 to A5; d&a 1.20).

The routes run against the in-memory store double; `test_definitions_store.py`
holds the same rules against PostgreSQL. Every write, also a refused one,
leaves one `papaia.audit/1` row that the kit's schema accepts.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from definitions_double import ANALYSIS, DATASET, METRIC, MemoryStore, body
from fastapi import Request
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from papaia_kit.audit import validate_event

from papaia_data.app import Services, create_app
from papaia_data.definitions import api as definitions_api
from papaia_data.health import HealthMonitor

CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def services(
    issuer: FakeIssuer, clock: FakeClock, rows: list[dict[str, Any]], store: MemoryStore
) -> Services:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    return wire(monitor, issuer, audit=rows.append, store=store)


@pytest.fixture
def client(services: Services) -> TestClient:
    return TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)


class Person:
    """Calls as one person with a Studio token of the given roles."""

    def __init__(self, client: TestClient, issuer: FakeIssuer, sub: str, roles: list[str]) -> None:
        self.client, self.issuer, self.sub, self.roles = client, issuer, sub, roles

    def headers(self) -> dict[str, str]:
        token = self.issuer.person_token(azp=STUDIO, aud=HOLDER, roles=self.roles, sub=self.sub)
        return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}

    def get(self, path: str) -> Any:
        return self.client.get(path, headers=self.headers())

    def post(self, path: str, payload: object) -> Any:
        return self.client.post(path, json=payload, headers=self.headers())


@pytest.fixture
def author(client: TestClient, issuer: FakeIssuer) -> Person:
    return Person(client, issuer, PERSON, ["data-author"])


@pytest.fixture
def second_author(client: TestClient, issuer: FakeIssuer) -> Person:
    return Person(client, issuer, "bea", ["data-author"])


@pytest.fixture
def member(client: TestClient, issuer: FakeIssuer) -> Person:
    return Person(client, issuer, "carla", ["data-member"])


def _lead(author: Person) -> None:
    assert author.post("/api/v1/datasets", {"id": "auftraege", **DATASET}).status_code == 201
    assert author.post("/api/v1/metrics", {"id": "auftragswert", **METRIC}).status_code == 201


def _valid(row: dict[str, Any]) -> dict[str, Any]:
    # The kit's outbox writer assigns `source_seq` when it stores the row.
    validate_event({**row, "source_seq": 1})
    return row


# --- DAT-02-A1 ---------------------------------------------------------------------


def test_dataset_and_metric_get_a_stable_id_and_version_1(
    author: Person, member: Person, rows: list[dict[str, Any]]
) -> None:
    created = author.post("/api/v1/datasets", {"id": "auftraege", **DATASET})
    assert created.status_code == 201
    dataset = created.json()
    assert (dataset["id"], dataset["version"], dataset["status"]) == ("auftraege", 1, "entwurf")
    assert dataset["responsible_sub"] == dataset["created_by"] == PERSON
    assert created.headers["cache-control"] == "no-store"
    assert created.headers["x-papaia-correlation-id"] == CORRELATION

    created = author.post("/api/v1/metrics", {"id": "auftragswert", **METRIC})
    assert created.status_code == 201
    metric = created.json()
    assert (metric["id"], metric["version"]) == ("auftragswert", 1)
    assert (metric["aggregate"], metric["dimensions_allowed"]) == ("sum", ["region", "order_date"])

    # Readable by every Data role under the same id and version.
    assert member.get("/api/v1/metrics/auftragswert/versions/1").json() == metric
    listed = member.get("/api/v1/metrics").json()
    assert [m["id"] for m in listed["metrics"]] == ["auftragswert"]

    first, second = (_valid(r) for r in rows)
    assert (first["operation"], first["effect"], first["result"]) == (
        "create_dataset",
        "write",
        "allowed",
    )
    assert first["object_ref"] == {"type": "dataset", "id": "auftraege@1"}
    assert second["object_ref"] == {"type": "metric", "id": "auftragswert@1"}
    assert (second["sub"], second["azp"], second["correlation_id"]) == (
        PERSON,
        STUDIO,
        CORRELATION,
    )
    assert "Auftragswert" not in json.dumps(rows)


# --- DAT-02-A2 ---------------------------------------------------------------------


def test_changing_the_fixed_filter_creates_version_2_and_keeps_version_1(
    author: Person, member: Person
) -> None:
    _lead(author)
    before = member.get("/api/v1/metrics/auftragswert/versions/1").json()
    changed = body(METRIC, fixed_filters=[{"field": "status", "op": "eq", "value": "offen"}])
    response = author.post("/api/v1/metrics/auftragswert/versions", {"base_version": 1, **changed})
    assert response.status_code == 201
    assert (response.json()["version"], response.json()["status"]) == (2, "entwurf")

    assert member.get("/api/v1/metrics/auftragswert/versions/1").json() == before
    history = member.get("/api/v1/metrics/auftragswert").json()
    assert history["latest_version"] == 2
    assert [v["version"] for v in history["versions"]] == [1, 2]
    assert history["versions"][0]["fixed_filters"] == METRIC["fixed_filters"]
    assert history["versions"][1]["fixed_filters"] == changed["fixed_filters"]


def test_an_unchanged_body_creates_no_new_version(author: Person) -> None:
    _lead(author)
    response = author.post("/api/v1/metrics/auftragswert/versions", {"base_version": 1, **METRIC})
    assert response.status_code == 200
    assert response.json()["version"] == 1
    assert author.get("/api/v1/metrics/auftragswert").json()["latest_version"] == 1


def test_a_dataset_version_keeps_the_metric_on_its_version(author: Person) -> None:
    _lead(author)
    changed = body(DATASET, title="Aufträge (neu)")
    assert (
        author.post("/api/v1/datasets/auftraege/versions", {"base_version": 1, **changed}).json()[
            "version"
        ]
        == 2
    )
    metric = author.get("/api/v1/metrics/auftragswert/versions/1").json()
    assert metric["dataset"] == {"id": "auftraege", "version": 1}


# --- DAT-02-A3 ---------------------------------------------------------------------


def test_usages_list_both_analyses_with_version(author: Person, member: Person) -> None:
    _lead(author)
    assert member.post("/api/v1/analyses", {"id": "nach-region", **ANALYSIS}).status_code == 201
    other = body(ANALYSIS, title="Auftragswert gesamt", dimensions=[], chart="kachel")
    assert member.post("/api/v1/analyses", {"id": "gesamt", **other}).status_code == 201
    response = member.get("/api/v1/metrics/auftragswert/usages")
    assert response.status_code == 200
    assert response.json() == {
        "metric": "auftragswert",
        "usages": [
            {"kind": "analysis", "id": "gesamt", "version": 1, "metric_version": 1},
            {"kind": "analysis", "id": "nach-region", "version": 1, "metric_version": 1},
        ],
        "other_usages": 0,
        "dashboards": [],
        "other_dashboards": 0,
    }


def test_usages_name_no_analysis_of_someone_else(
    author: Person, member: Person, second_author: Person
) -> None:
    _lead(author)
    assert member.post("/api/v1/analyses", {"id": "nach-region", **ANALYSIS}).status_code == 201
    other = body(ANALYSIS, title="Auftragswert gesamt", dimensions=[], chart="kachel")
    assert second_author.post("/api/v1/analyses", {"id": "geheim", **other}).status_code == 201
    response = member.get("/api/v1/metrics/auftragswert/usages")
    assert response.status_code == 200
    assert "geheim" not in response.text
    assert response.json() == {
        "metric": "auftragswert",
        "usages": [{"kind": "analysis", "id": "nach-region", "version": 1, "metric_version": 1}],
        "other_usages": 1,
        "dashboards": [],
        "other_dashboards": 0,
    }
    # The author of the metric sees only a count, too.
    assert author.get("/api/v1/metrics/auftragswert/usages").json() == {
        "metric": "auftragswert",
        "usages": [],
        "other_usages": 2,
        "dashboards": [],
        "other_dashboards": 0,
    }


def test_analysis_takes_the_highest_class_and_belongs_to_its_maker(
    author: Person, member: Person, second_author: Person
) -> None:
    _lead(author)
    created = member.post("/api/v1/analyses", {"id": "nach-region", **ANALYSIS})
    assert created.status_code == 201
    analysis = created.json()
    assert (analysis["data_class"], analysis["responsible_sub"]) == ("internal", "carla")
    assert member.get("/api/v1/analyses/nach-region/versions/1").status_code == 200
    # Someone else sees neither the analysis nor that it exists.
    for path in ("/api/v1/analyses/nach-region/versions/1", "/api/v1/analyses/nach-region"):
        refused = second_author.get(path)
        assert refused.status_code == 404
        assert refused.json()["code"] == "PK-ACCESS-001"
    assert second_author.get("/api/v1/analyses").json() == {"analyses": []}
    changed = body(ANALYSIS, chart="tabelle")
    response = second_author.post(
        "/api/v1/analyses/nach-region/versions", {"base_version": 1, **changed}
    )
    assert response.status_code == 404
    assert (
        member.post("/api/v1/analyses/nach-region/versions", {"base_version": 1, **changed}).json()[
            "version"
        ]
        == 2
    )


# --- DAT-02-A4 ---------------------------------------------------------------------


def test_the_second_save_on_the_same_version_is_a_conflict(
    author: Person, second_author: Person, rows: list[dict[str, Any]]
) -> None:
    _lead(author)
    first = body(METRIC, description="Summe netto")
    second = body(METRIC, description="Summe brutto")
    path = "/api/v1/metrics/auftragswert/versions"
    assert author.post(path, {"base_version": 1, **first}).status_code == 201
    response = second_author.post(path, {"base_version": 1, **second})
    assert response.status_code == 409
    assert response.json()["code"] == "PK-CONFLICT-001"
    assert response.json()["correlation_id"] == CORRELATION
    history = author.get("/api/v1/metrics/auftragswert").json()
    assert [v["description"] for v in history["versions"]] == [
        "Summe der Auftragswerte",
        "Summe netto",
    ]
    row = _valid(rows[-1])
    assert (row["result"], row["error_code"], row["sub"]) == ("error", "PK-CONFLICT-001", "bea")
    assert row["object_ref"] == {"type": "metric", "id": "auftragswert"}


def test_creating_an_existing_id_is_a_conflict(author: Person) -> None:
    _lead(author)
    response = author.post("/api/v1/metrics", {"id": "auftragswert", **METRIC})
    assert response.status_code == 409
    assert author.get("/api/v1/metrics/auftragswert").json()["latest_version"] == 1


# --- DAT-02-A5 ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [{"aggregate": "median"}, {"field": "margin"}, {"aggregate": "sum", "field": "region"}],
    ids=["aggregate-outside-list", "field-not-described", "sum-over-text"],
)
def test_an_invalid_metric_answers_422_and_creates_nothing(
    author: Person, changes: dict[str, Any], rows: list[dict[str, Any]], store: MemoryStore
) -> None:
    assert author.post("/api/v1/datasets", {"id": "auftraege", **DATASET}).status_code == 201
    response = author.post("/api/v1/metrics", {"id": "auftragswert", **body(METRIC, **changes)})
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"
    assert response.json()["class"] == "invalid_input"
    assert ("metric", "auftragswert") not in store.heads
    assert author.get("/api/v1/metrics/auftragswert").status_code == 404
    row = _valid(rows[-1])
    assert (row["operation"], row["result"], row["error_code"]) == (
        "create_metric",
        "error",
        "PK-INPUT-001",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"id": "auftragswert", **METRIC, "expression": "SUM(order_value) * 2"},
        {"id": "Auftragswert", **METRIC},
        {**METRIC},
        {"id": "auftragswert", **body(METRIC, dataset={"id": "fehlt", "version": 1})},
        {"id": "auftragswert", **body(METRIC, dataset={"id": "auftraege", "version": 2})},
        ["not", "an", "object"],
    ],
    ids=[
        "unknown-field",
        "malformed-id",
        "missing-id",
        "unknown-dataset",
        "unknown-version",
        "list",
    ],
)
def test_malformed_bodies_answer_422(author: Person, payload: object) -> None:
    assert author.post("/api/v1/datasets", {"id": "auftraege", **DATASET}).status_code == 201
    response = author.post("/api/v1/metrics", payload)
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"


def test_a_body_must_be_strict_json(author: Person) -> None:
    headers = author.headers()
    for content, media in (
        (b'{"id": NaN}', "application/json"),
        (b"{", "application/json"),
        (json.dumps({"id": "x", **DATASET}).encode(), "text/plain"),
        (b"x" * (256 * 1024 + 1), "application/json"),
    ):
        response = author.client.post(
            "/api/v1/datasets", content=content, headers={**headers, "Content-Type": media}
        )
        assert response.status_code == 422, content[:20]


def test_new_version_needs_a_base_version(author: Person) -> None:
    _lead(author)
    for base in (None, 0, "1", True):
        payload: dict[str, Any] = {**METRIC} if base is None else {"base_version": base, **METRIC}
        response = author.post("/api/v1/metrics/auftragswert/versions", payload)
        assert response.status_code == 422, base


def test_path_ids_and_versions_are_checked(member: Person, author: Person) -> None:
    _lead(author)
    for path in (
        "/api/v1/metrics/Auftragswert",
        "/api/v1/metrics/auftragswert/versions/0",
        "/api/v1/metrics/auftragswert/versions/x",
        "/api/v1/metrics/auftragswert/versions/99999999999",
        "/api/v1/metrics?all=1",
    ):
        assert member.get(path).status_code == 422, path
    assert member.get("/api/v1/metrics/auftragswert/versions/2").status_code == 404
    assert member.get("/api/v1/metrics/fehlt/usages").status_code == 404
    response = author.post("/api/v1/metrics/Fehlt/versions", {"base_version": 1, **METRIC})
    assert response.status_code == 422
    response = author.post("/api/v1/metrics/fehlt/versions", {"base_version": 1, **METRIC})
    assert response.status_code == 404


# --- rights ------------------------------------------------------------------------


class _BrokenStore(MemoryStore):
    async def create(self, kind: Any, object_id: str, new: Any) -> Any:
        raise RuntimeError("connection lost")


def test_an_unexpected_failure_of_a_write_is_audited_and_answers_500(
    issuer: FakeIssuer, clock: FakeClock, rows: list[dict[str, Any]]
) -> None:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    services = wire(monitor, issuer, audit=rows.append, store=_BrokenStore())
    client = TestClient(create_app(services), base_url=PUBLIC, raise_server_exceptions=False)
    author = Person(client, issuer, PERSON, ["data-author"])
    response = author.post("/api/v1/datasets", {"id": "auftraege", **DATASET})
    assert response.status_code == 500
    assert response.json()["code"] == "PK-INTERNAL-001"
    assert "connection lost" not in response.text
    row = _valid(rows[-1])
    assert (row["operation"], row["result"], row["error_code"]) == (
        "create_dataset",
        "error",
        "PK-INTERNAL-001",
    )
    assert len(rows) == 1


def _large_body(sent: list[int]) -> Any:
    chunks = 64  # 4 MiB in 64 KiB chunks, no Content-Length

    async def receive() -> dict[str, Any]:
        sent.append(1)
        return {"type": "http.request", "body": b"x" * 65536, "more_body": len(sent) < chunks}

    return receive


def test_a_chunked_body_stops_at_the_limit() -> None:
    sent: list[int] = []
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/datasets",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
    }
    request = Request(scope, _large_body(sent))
    with pytest.raises(definitions_api._Refused) as raised:
        asyncio.run(definitions_api._json_body(request))
    assert raised.value.status == 422
    assert len(sent) <= definitions_api.MAX_BODY // 65536 + 1


def test_a_member_cannot_write_datasets_or_metrics(
    member: Person, rows: list[dict[str, Any]]
) -> None:
    response = member.post("/api/v1/datasets", {"id": "auftraege", **DATASET})
    assert response.status_code == 403
    (row,) = rows
    assert (row["result"], row["operation"]) == ("denied", "create_dataset")


def test_the_store_opens_and_closes_with_the_application(
    services: Services, store: MemoryStore
) -> None:
    with TestClient(create_app(services), base_url=PUBLIC):
        assert (store.opened, store.closed) == (1, 0)
    assert (store.opened, store.closed) == (1, 1)


def test_writes_through_the_own_interface_name_no_audience(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    issuer.person_roles = ["data-author"]
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    assert client.get("/auth/callback", params=answer).status_code == 303
    response = client.post("/api/v1/datasets", json={"id": "auftraege", **DATASET})
    assert response.status_code == 201
    row = _valid(rows[-1])
    assert (row["azp"], row["aud"], row["origin_source"]) == ("papaia-data-ui", None, "azp")
