"""Data's part of the platform inventory in `papaia.inventory/1` (OPS-24-A1, GV-16, GV-17).

One item per metric, checked against the kit's schema before it leaves; no
content (no description, no synonym, no filter value). Read by `data-admin`
only, checked on every request.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

import pytest
from definitions_double import MemoryStore
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from jsonschema import Draft202012Validator
from papaia_kit import schemas_dir

from papaia_data import demo, inventory
from papaia_data.app import Services, create_app
from papaia_data.definitions import model
from papaia_data.health import HealthMonitor

SCHEMA = json.loads((schemas_dir() / "inventory.v1.schema.json").read_text("utf-8"))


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

    return wire(
        HealthMonitor(database=up, identity=up, clock=clock), issuer, audit=rows.append, store=store
    )


@pytest.fixture
def client(services: Services) -> TestClient:
    return TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)


def _headers(issuer: FakeIssuer, roles: list[str]) -> dict[str, str]:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=roles, sub=PERSON)
    return {"Authorization": f"Bearer {token}"}


class _Api:
    def __init__(self, client: TestClient, headers: dict[str, str]) -> None:
        self.client, self.headers = client, headers

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        response = self.client.request(method, path, json=body, headers=self.headers)
        return response.status_code, response.json()


@pytest.fixture
def seeded(client: TestClient, issuer: FakeIssuer) -> None:
    demo.seed(_Api(client, _headers(issuer, ["data-author"])), "sha256:" + "5e" * 32)


def _checksum(document: dict[str, Any]) -> str:
    body = {k: v for k, v in document.items() if k != "checksum"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@pytest.mark.usefixtures("seeded")
def test_inventory_lists_the_metrics_valid_against_the_kit_schema(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    written = len(rows)
    response = client.get("/api/v1/inventory", headers=_headers(issuer, ["data-admin"]))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    document = response.json()
    Draft202012Validator(SCHEMA).validate(document)
    assert document["format"] == "papaia.inventory/1"
    assert document["sources"] == [{"module": "data", "status": "erreichbar"}]
    assert document["checksum"] == _checksum(document)
    assert [i["id"] for i in document["items"]] == [
        "data:metric:auftragsanzahl",
        "data:metric:auftragswert",
    ]
    item = document["items"][1]
    assert item == {
        "id": "data:metric:auftragswert",
        "kind": "metric",
        "module": "data",
        "title": "Auftragswert",
        "version": "1",
        "state": "entwurf",
        "owner_sub": PERSON,
        "shared_with": {"groups": [], "persons": 0},
        "catalog_entries": [
            {"catalog_id": "mcp-mssql", "operations": ["sql_run_select"], "effect": "read"}
        ],
        "max_data_class": "confidential",
        "service_accounts": [],
        "created_at": item["created_at"],
        "flags": [],
    }
    date.fromisoformat(item["created_at"])
    assert len(rows) == written  # a read leaves no audit row


@pytest.mark.usefixtures("seeded")
def test_the_inventory_carries_no_content(client: TestClient, issuer: FakeIssuer) -> None:
    text = client.get("/api/v1/inventory", headers=_headers(issuer, ["data-admin"])).text
    metric = demo.METRICS[0][1]
    for content in (metric["description"], *metric["synonyms"], "nettowert", "vertrieb.Auftraege"):
        assert content not in text


def test_state_follows_the_review_status() -> None:
    assert inventory.STATES == {
        "entwurf": "entwurf",
        "geprueft": "geprüft",
        "veraltet": "stillgelegt",
        "zurueckgezogen": "stillgelegt",
    }


def test_empty_inventory_is_valid(client: TestClient, issuer: FakeIssuer) -> None:
    document = client.get("/api/v1/inventory", headers=_headers(issuer, ["data-admin"])).json()
    Draft202012Validator(SCHEMA).validate(document)
    assert document["items"] == []


@pytest.mark.parametrize("role", ["data-member", "data-author", "data-reviewer"])
def test_only_data_admin_reads_the_inventory(
    client: TestClient, issuer: FakeIssuer, role: str, rows: list[dict[str, Any]]
) -> None:
    response = client.get("/api/v1/inventory", headers=_headers(issuer, [role]))
    assert response.status_code == 403
    assert response.json()["code"] == "PK-ACCESS-001"
    assert [r["result"] for r in rows] == ["denied"]


def test_query_parameters_are_refused(client: TestClient, issuer: FakeIssuer) -> None:
    response = client.get("/api/v1/inventory?module=flow", headers=_headers(issuer, ["data-admin"]))
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"


def test_a_document_against_the_schema_is_not_served() -> None:
    with pytest.raises(inventory.InventoryError):
        inventory.document([{"id": "data:metric:x", "kind": "metric"}], date(2026, 11, 23))


def _none(content: Any) -> list[Any]:
    return []


def _two(content: Any) -> list[Any]:
    ref = model.Ref(**content["dataset"])
    return [ref, ref]


def _missing(content: Any) -> list[Any]:
    raise KeyError("dataset")


@pytest.mark.usefixtures("seeded")
@pytest.mark.parametrize("refs", [_none, _two, _missing])
def test_a_metric_of_unexpected_shape_answers_the_error_envelope(
    client: TestClient, issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch, refs: Any
) -> None:
    # A stored metric must name exactly one dataset version; anything else is
    # an internal error in the envelope of the kit, never a bare 500.
    monkeypatch.setattr(inventory.model, "dataset_refs", refs)
    response = client.get("/api/v1/inventory", headers=_headers(issuer, ["data-admin"]))
    assert response.status_code == 500
    assert response.json()["code"] == "PK-INTERNAL-001"
    assert response.headers["Cache-Control"] == "no-store"
