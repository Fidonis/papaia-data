"""Handover of an analysis version to Studio and the way back (DAT-17, DAT-18; d&a 1.11).

`POST /api/v1/analyses/{id}/handover` builds the handover object, exchanges
the session token of Data's own interface for the audience `papaia-studio`
(one hop, RE-59), sends the object to Studio's gateway and keeps the address
of the draft at the analysis. `GET` on the same path shows whether the
handover is offered and every handover of the analysis with its draft. A
refusal of Studio (unknown contract version, no right) is named, and the
analysis stays as it was (DAT-17-A4, DAT-18-A6). Data builds no dashboard
itself (DAT-18-A7).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from definitions_double import ANALYSIS, DATASET, METRIC, MemoryStore, body
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, UI, FakeClock, FakeIssuer, wire
from jsonschema import Draft202012Validator, FormatChecker
from papaia_kit.audit import validate_event
from studio_double import (
    DRAFT_URL,
    HANDOVER_URL,
    FakeGateway,
    builder_entry,
    catalog,
    studio_entry,
)

from papaia_data.app import Services, create_app
from papaia_data.definitions.model import Ref
from papaia_data.definitions.store import NewVersion
from papaia_data.handover.studio import Studio
from papaia_data.health import HealthMonitor

SCHEMA_FILE = Path(__file__).resolve().parents[3] / "schemas" / "data-handover-1.json"
CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
PATH = "/api/v1/analyses/nach-region/handover"
OTHER = "5c1e2d3f-4a5b-4c6d-8e7f-9a0b1c2d3e4f"


def _seeded() -> MemoryStore:
    store = MemoryStore()

    async def seed() -> None:
        await store.create("dataset", "auftraege", NewVersion(body(DATASET), "internal", PERSON))
        await store.create(
            "metric",
            "auftragswert",
            NewVersion(body(METRIC), "internal", PERSON, (Ref("auftraege", 1),)),
        )
        await store.create(
            "analysis",
            "nach-region",
            NewVersion(body(ANALYSIS), "internal", PERSON, (Ref("auftragswert", 1),)),
        )
        await store.create(
            "analysis",
            "fremd",
            NewVersion(body(ANALYSIS), "internal", OTHER, (Ref("auftragswert", 1),)),
        )

    asyncio.run(seed())
    return store


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def store() -> MemoryStore:
    return _seeded()


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def offered() -> dict[str, bool]:
    return {"studio": True}


@pytest.fixture
def services(  # noqa: PLR0917 - pytest passes fixtures by position
    issuer: FakeIssuer,
    clock: FakeClock,
    rows: list[dict[str, Any]],
    store: MemoryStore,
    gateway: FakeGateway,
    offered: dict[str, bool],
) -> Services:
    async def up() -> bool:
        return True

    def current() -> Any:
        if not offered["studio"]:
            return catalog()
        # "builders": Studio's surface names only roles the person does not hold.
        return catalog(builder_entry() if offered.get("builders") else studio_entry())

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    studio = Studio(current, gateway)
    return wire(monitor, issuer, audit=rows.append, store=store, studio=studio)


@pytest.fixture
def client(services: Services, issuer: FakeIssuer) -> TestClient:
    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    issuer.person_roles = ["data-member"]
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    assert client.get("/auth/callback", params=answer).status_code == 303
    return client


def _hand_over(client: TestClient, payload: object = None, **headers: str) -> Any:
    return client.post(
        PATH,
        json={"version": 1} if payload is None else payload,
        headers={"X-Papaia-Correlation-Id": CORRELATION, **headers},
    )


def _schema() -> Draft202012Validator:
    document = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    return Draft202012Validator(document, format_checker=FormatChecker())


# --- handing over -------------------------------------------------------------


def test_handover_sends_a_valid_object_and_answers_the_draft(
    client: TestClient, gateway: FakeGateway, issuer: FakeIssuer
) -> None:
    response = _hand_over(client)
    assert response.status_code == 201, response.text
    answer = response.json()
    assert answer["state"] == "accepted"
    assert answer["draft_url"] == DRAFT_URL
    assert answer["draft_id"] == "d-1"
    assert answer["analysis"] == {"id": "nach-region", "version": 1}
    (call,) = gateway.calls
    assert call["url"] == HANDOVER_URL
    assert sorted(_schema().iter_errors(call["body"]), key=str) == []
    assert call["body"] == answer["handover"]
    assert call["body"]["return_url"] == f"{PUBLIC}/analyses/nach-region/versions/1"
    # The token Studio gets: the person's, exchanged in one hop by Data's
    # interface for Studio's audience; never the session token itself.
    token = call["headers"]["Authorization"].removeprefix("Bearer ")
    claims = issuer.claims(token)
    assert (claims["aud"], claims["azp"], claims["sub"]) == ("papaia-studio", UI, PERSON)
    assert call["headers"]["X-Papaia-Correlation-Id"] == CORRELATION


def test_the_way_back_shows_the_draft_at_the_analysis(client: TestClient) -> None:
    _hand_over(client)
    response = client.get(PATH)
    assert response.status_code == 200
    shown = response.json()
    assert shown["analysis"] == "nach-region"
    assert shown["offered"] is True
    (handover,) = shown["handovers"]
    assert handover["analysis_version"] == 1
    assert (handover["state"], handover["draft_url"]) == ("accepted", DRAFT_URL)
    assert sorted(_schema().iter_errors(handover["handover"]), key=str) == []


def test_a_repeated_handover_returns_the_first_answer(
    client: TestClient, gateway: FakeGateway
) -> None:
    first = _hand_over(client).json()
    again = _hand_over(client)
    assert again.status_code == 200
    assert again.json() == first
    # One object per analysis version: Studio was asked once.
    assert len(gateway.calls) == 1


def test_a_retry_after_a_failure_keeps_the_idempotency_key(
    client: TestClient, gateway: FakeGateway
) -> None:
    gateway.reply = OSError("connection refused")
    assert _hand_over(client).status_code == 503
    gateway.reply = FakeGateway().reply
    assert _hand_over(client).status_code == 201
    first, second = gateway.calls
    assert first["body"]["idempotency_key"] == second["body"]["idempotency_key"]


def test_a_new_analysis_version_gets_its_own_key(
    client: TestClient, gateway: FakeGateway, store: MemoryStore
) -> None:
    asyncio.run(
        store.add_version(
            "analysis",
            "nach-region",
            1,
            NewVersion(
                body(ANALYSIS, chart="linie"), "internal", PERSON, (Ref("auftragswert", 1),)
            ),
        )
    )
    assert _hand_over(client).status_code == 201
    assert _hand_over(client, {"version": 2}).status_code == 201
    first, second = gateway.calls
    assert first["body"]["idempotency_key"] != second["body"]["idempotency_key"]
    assert second["body"]["analysis"] == {"id": "nach-region", "version": 2}


# --- refusals -------------------------------------------------------------------


def test_studio_refusing_the_contract_version_is_named_and_the_analysis_stays(
    client: TestClient, gateway: FakeGateway, store: MemoryStore
) -> None:
    gateway.refuse(422, "STUDIO-HANDOVER-001", "invalid_input")
    before = asyncio.run(store.history("analysis", "nach-region"))
    response = _hand_over(client)
    assert response.status_code == 409
    error = response.json()
    assert (error["code"], error["class"]) == ("PK-CONTRACT-001", "contract_mismatch")
    assert error["contract_code"] == "data-handover-1"
    assert asyncio.run(store.history("analysis", "nach-region")) == before
    (handover,) = client.get(PATH).json()["handovers"]
    assert (handover["state"], handover["studio_code"]) == ("refused", "STUDIO-HANDOVER-001")
    assert handover["draft_url"] is None


def test_studio_refusing_the_build_right_is_named_and_no_draft_is_kept(
    client: TestClient, gateway: FakeGateway
) -> None:
    gateway.refuse(403, "STUDIO-BUILD-001", "forbidden_or_not_found")
    response = _hand_over(client)
    assert response.status_code == 403
    error = response.json()
    # Studio's refusal is Data's own message (d&a 1.10 step 5, RE-77).
    assert (error["code"], error["class"]) == ("DATA-BUILD-RIGHT", "forbidden_or_not_found")
    (handover,) = client.get(PATH).json()["handovers"]
    assert (handover["state"], handover["studio_code"]) == ("refused", "STUDIO-BUILD-001")
    assert handover["draft_id"] is None


def test_another_refusal_of_the_right_stays_the_access_refusal(
    client: TestClient, gateway: FakeGateway
) -> None:
    gateway.refuse(403, "STUDIO-ACCESS-002", "forbidden_or_not_found")
    response = _hand_over(client)
    assert response.status_code == 403
    assert response.json()["code"] == "PK-ACCESS-001"


def test_without_build_right_in_the_catalog_nothing_is_sent(
    client: TestClient, gateway: FakeGateway, offered: dict[str, bool], rows: list[dict[str, Any]]
) -> None:
    offered["builders"] = True
    response = _hand_over(client)
    assert response.status_code == 403
    error = response.json()
    assert (error["code"], error["class"]) == ("DATA-BUILD-RIGHT", "forbidden_or_not_found")
    assert gateway.calls == []
    # Nothing was opened at the analysis: no half handover.
    assert client.get(PATH).json()["handovers"] == []
    (row,) = rows
    assert (row["result"], row["error_code"]) == ("error", "DATA-BUILD-RIGHT")
    validate_event({**row, "source_seq": 1})


def test_without_studio_in_the_catalog_the_handover_is_not_offered(
    client: TestClient, gateway: FakeGateway, offered: dict[str, bool]
) -> None:
    offered["studio"] = False
    assert client.get(PATH).json() == {"analysis": "nach-region", "offered": False, "handovers": []}
    response = _hand_over(client)
    assert response.status_code == 503
    assert response.json()["code"] == "PK-UPSTREAM-001"
    assert gateway.calls == []


def test_an_analysis_of_someone_else_is_not_found(client: TestClient, gateway: FakeGateway) -> None:
    response = client.post("/api/v1/analyses/fremd/handover", json={"version": 1}, headers={})
    assert response.status_code == 404
    assert client.get("/api/v1/analyses/fremd/handover").status_code == 404
    assert gateway.calls == []


@pytest.mark.parametrize(
    "payload",
    [{}, {"version": 0}, {"version": "1"}, {"version": True}, {"version": 1, "rows": []}, []],
)
def test_invalid_bodies_are_refused_before_anything_is_sent(
    client: TestClient, gateway: FakeGateway, payload: object
) -> None:
    response = _hand_over(client, payload)
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"
    assert gateway.calls == []


def test_an_unknown_version_is_not_found(client: TestClient, gateway: FakeGateway) -> None:
    assert _hand_over(client, {"version": 9}).status_code == 404
    assert gateway.calls == []


def test_an_analysis_the_contract_cannot_express_is_refused(
    client: TestClient, gateway: FakeGateway, store: MemoryStore
) -> None:
    filters = [{"field": "region", "op": "ne", "value": "Nord", "viewer_changeable": False}]
    asyncio.run(
        store.add_version(
            "analysis",
            "nach-region",
            1,
            NewVersion(
                body(ANALYSIS, filters=filters), "internal", PERSON, (Ref("auftragswert", 1),)
            ),
        )
    )
    response = _hand_over(client, {"version": 2})
    assert response.status_code == 422
    assert gateway.calls == []


def test_only_the_interface_session_hands_over(
    services: Services, issuer: FakeIssuer, gateway: FakeGateway, rows: list[dict[str, Any]]
) -> None:
    client = TestClient(create_app(services), base_url=PUBLIC)
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-member"])
    response = client.post(PATH, json={"version": 1}, headers={"Authorization": f"Bearer {token}"})
    # A received token is never the subject of the exchange for Studio (RE-59).
    assert response.status_code == 403
    assert gateway.calls == []
    assert [row["result"] for row in rows] == ["denied"]


# --- audit ---------------------------------------------------------------------


def test_every_handover_leaves_one_audit_row_without_token(
    client: TestClient, gateway: FakeGateway, rows: list[dict[str, Any]]
) -> None:
    _hand_over(client)
    (accepted,) = rows
    assert accepted["operation"] == "hand_over_analysis"
    assert accepted["effect"] == "send"
    assert accepted["result"] == "allowed"
    assert accepted["object_ref"] == {"type": "analysis", "id": "nach-region@1"}
    assert accepted["data_class"] == "internal"
    assert accepted["correlation_id"] == CORRELATION
    # The kit's outbox writer assigns `source_seq` when it stores the row.
    validate_event({**accepted, "source_seq": 1})
    (call,) = gateway.calls
    token = call["headers"]["Authorization"].removeprefix("Bearer ")
    assert token not in json.dumps(accepted)


def test_a_refused_handover_leaves_an_error_row(
    client: TestClient, gateway: FakeGateway, rows: list[dict[str, Any]]
) -> None:
    gateway.refuse(403, "STUDIO-BUILD-001", "forbidden_or_not_found")
    _hand_over(client)
    (row,) = rows
    assert (row["result"], row["error_code"]) == ("error", "DATA-BUILD-RIGHT")
    validate_event({**row, "source_seq": 1})
    text = json.dumps(row)
    for call in gateway.calls:
        assert call["headers"]["Authorization"].removeprefix("Bearer ") not in text
    assert DRAFT_URL not in text


# --- no dashboard functions in Data (DAT-18-A7) ----------------------------------


def test_data_has_no_route_to_build_or_store_dashboards(services: Services) -> None:
    app = create_app(services)
    paths = " ".join(getattr(route, "path", "") for route in app.routes).lower()
    for word in ("dashboard", "layout", "widget", "board"):
        assert word not in paths
