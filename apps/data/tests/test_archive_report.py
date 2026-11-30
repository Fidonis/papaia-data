"""Proof report of an analysis in the archive (DAT-13, PLT-72; d&a 1.13 F-D13, Ä-11).

The only write of Data: after the person confirmed target and title, the
analysis is executed afresh with her exchanged token, rendered as a PDF in
memory and uploaded with `upload_document` of the archive's tool server, at
most once, with her token. The archive double keeps what was uploaded with its
owner and, like an archive without default shares, shows a document to its
owner only (Ä-11).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from archive_double import (
    ANALYSIS,
    DATASET,
    DORA,
    METRIC,
    SQL_DATASET,
    TASK,
    UPLOAD_SCHEMA,
    ArchiveDouble,
    archive_operations,
    full,
)
from definitions_double import MemoryStore
from fastapi.testclient import TestClient
from identity_double import PERSON, PUBLIC, STUDIO, UI, FakeClock, FakeIssuer, wire
from papaia_kit.audit import validate_event
from papaia_kit.errors import ErrorClass
from source_double import ToolServer, entry, operation, serve, write_catalog
from starlette.requests import Request

from papaia_data.app import Services, create_app
from papaia_data.archive.execution import NotExecutable, ReferenceExecution
from papaia_data.authz import RULES, Caller
from papaia_data.definitions.model import Ref, Version
from papaia_data.definitions.store import NewVersion
from papaia_data.health import HealthMonitor
from papaia_data.sources import PaperlessReader, SourceError
from papaia_data.sources.mcp import McpTransport, ToolCallFailed
from papaia_data.ui.texts import text

CORRELATION = "6d2b9c1e-3f4a-4b5c-8d6e-7f8091a2b3c4"
ANNA = PERSON
BEN = "7d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6"
PATH = "/api/v1/analyses/belege-nach-typ/archive"
TITLE = "Belege nach Typ (Nachweis)"
_LIST = next(rule for rule in RULES if rule.operation == "list_sources")


def _seed(store: MemoryStore) -> None:
    async def seed() -> None:
        await store.create("dataset", "belege", NewVersion(full(DATASET), "internal", ANNA))
        await store.create("dataset", "auftraege", NewVersion(full(SQL_DATASET), "internal", ANNA))
        await store.create(
            "metric",
            "anzahl-belege",
            NewVersion(full(METRIC), "internal", ANNA, (Ref("belege", 1),)),
        )
        await store.create(
            "metric",
            "anzahl-auftraege",
            NewVersion(
                {
                    **full(METRIC),
                    "title": "Anzahl Aufträge",
                    "dataset": {"id": "auftraege", "version": 1},
                },
                "internal",
                ANNA,
                (Ref("auftraege", 1),),
            ),
        )
        await store.create(
            "metric",
            "vertrauliche-belege",
            NewVersion(
                {**full(METRIC), "title": "Vertrauliche Belege", "data_class": "confidential"},
                "confidential",
                ANNA,
                (Ref("belege", 1),),
            ),
        )
        refs = (Ref("anzahl-belege", 1),)
        for analysis_id, owner in (("belege-nach-typ", ANNA), ("doras-belege", DORA)):
            await store.create(
                "analysis", analysis_id, NewVersion(full(ANALYSIS), "internal", owner, refs)
            )
        await store.create(
            "analysis",
            "auftraege-gesamt",
            NewVersion(
                {**full(ANALYSIS), "metrics": [{"id": "anzahl-auftraege", "version": 1}]},
                "internal",
                ANNA,
                (Ref("anzahl-auftraege", 1),),
            ),
        )
        await store.create(
            "analysis",
            "vertraulich",
            NewVersion(
                {**full(ANALYSIS), "metrics": [{"id": "vertrauliche-belege", "version": 1}]},
                "confidential",
                ANNA,
                (Ref("vertrauliche-belege", 1),),
            ),
        )

    asyncio.run(seed())


# --- fixtures -----------------------------------------------------------------


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def catalog_file(tmp_path: Path) -> Path:
    return tmp_path / "services.json"


@pytest.fixture
def store() -> MemoryStore:
    store = MemoryStore()
    _seed(store)
    return store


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

    return wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        audit=rows.append,
        catalog_file=catalog_file,
        store=store,
    )


@pytest.fixture
def archive() -> ArchiveDouble:
    return ArchiveDouble()


@pytest.fixture
def paperless(services: Services, clock: FakeClock, archive: ArchiveDouble) -> ToolServer:
    return ToolServer(
        "mcp-paperless", services.sign_in.identity.keys, clock=clock, answer=archive.answer
    )


@pytest.fixture
def address(paperless: ToolServer) -> Iterator[str]:
    served = serve(paperless)
    yield next(served)
    next(served, None)


@pytest.fixture
def upload_class() -> str:
    return "internal"


@pytest.fixture
def catalog(catalog_file: Path, address: str, upload_class: str) -> Path:
    operations = archive_operations(upload_class)
    write_catalog(catalog_file, [entry("paperless", "mcp-paperless", address, operations)])
    return catalog_file


def _signed_in(services: Services, issuer: FakeIssuer, sub: str) -> TestClient:
    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    issuer.person_roles = ["data-member"]
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"], sub=sub)
    assert client.get("/auth/callback", params=answer).status_code == 303
    return client


@pytest.fixture
def anna(services: Services, issuer: FakeIssuer, catalog: Path) -> TestClient:
    return _signed_in(services, issuer, ANNA)


def _confirmed(**changes: Any) -> dict[str, Any]:
    return {"version": 1, "target": "paperless", "title": TITLE, "confirmed": True, **changes}


def _archive(client: TestClient, payload: object = None, path: str = PATH) -> Any:
    return client.post(
        path,
        json=_confirmed() if payload is None else payload,
        headers={"X-Papaia-Correlation-Id": CORRELATION},
    )


def _pdf_text(document: bytes) -> str:
    """The text shown on the pages: every string of a `Tj` operator, in order."""
    shown = []
    for raw in re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", document, re.DOTALL):
        unescaped = re.sub(rb"\\(.)", rb"\1", raw)
        shown.append(unescaped.decode("cp1252"))
    return "\n".join(shown)


def _uploads(paperless: ToolServer) -> list[dict[str, Any]]:
    return [call for call in paperless.calls if call["name"] == "upload_document"]


def _caller(services: Services, issuer: FakeIssuer, sub: str) -> Caller:
    token = issuer.person_token(azp=STUDIO, aud="papaia-data", sub=sub, roles=["data-member"])
    headers = {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/sources",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    return services.access.check(Request(scope), _LIST)


def _data_row(rows: list[dict[str, Any]]) -> dict[str, Any]:
    (row,) = [r for r in rows if r["operation"] == "archive_analysis"]
    return row


# --- DAT-13-A1: the report in the archive, owner A ------------------------------


def test_report_is_stored_with_a_as_owner_and_holds_every_part(
    anna: TestClient, archive: ArchiveDouble, paperless: ToolServer
) -> None:
    response = _archive(anna)
    assert response.status_code == 201, response.text
    (upload,) = archive.uploads
    assert upload["sub"] == ANNA
    stored = archive.documents[-1]
    assert (stored["owner"], stored["title"]) == (ANNA, TITLE)
    pdf = upload["content"]
    assert pdf.startswith(b"%PDF-1.4\n")
    assert pdf.rstrip().endswith(b"%%EOF")
    shown = _pdf_text(pdf)
    # Result table, freshly counted with A's token: 8 documents, 3 types.
    assert "Ergebnis" in shown
    for line in ("Rechnung", "Angebot", "Vertrag"):
        assert line in shown
    assert re.search(r"Anzahl Belege\s+Rechnung\s+3", shown)
    assert re.search(r"Anzahl Belege\s+Vertrag\s+2", shown)
    # Query (the call), source, time of reading, review status, acting person.
    assert "search_documents" in shown
    assert "list_document_types" in shown
    assert "paperless" in shown
    assert "Stand: 2027-01-15T08:00:00.000Z" in shown
    assert "Prüfstatus" in shown
    assert "entwurf" in shown
    assert "Datenklasse: internal" in shown
    assert "Auswertung: belege-nach-typ, Version 1" in shown
    assert "Kennzahl: anzahl-belege, Version 1" in shown
    assert f"Handelnde Person: Anna Beispiel ({ANNA})" in shown
    assert TITLE in shown


def test_upload_runs_once_with_the_persons_exchanged_token(
    anna: TestClient, paperless: ToolServer
) -> None:
    assert _archive(anna).status_code == 201
    (call,) = _uploads(paperless)
    upload_principal = paperless.principals[paperless.calls.index(call)]
    assert (upload_principal.sub, upload_principal.azp) == (ANNA, UI)
    arguments = call["arguments"]
    assert set(arguments) == {"file_base64", "filename", "title"}
    assert arguments["title"] == TITLE
    assert arguments["filename"] == "nachweis-belege-nach-typ-v1.pdf"


def test_receipt_names_target_title_task_and_report_digest(
    anna: TestClient, archive: ArchiveDouble
) -> None:
    receipt = _archive(anna).json()
    pdf = archive.uploads[0]["content"]
    assert receipt == {
        "state": "stored",
        "analysis": {"id": "belege-nach-typ", "version": 1},
        "target": "paperless",
        "title": TITLE,
        "task_id": TASK,
        "report": {"sha256": hashlib.sha256(pdf).hexdigest(), "bytes": len(pdf)},
        "stored_at": "2027-01-15T08:00:00.000Z",
        "correlation_id": CORRELATION,
    }


# --- DAT-13-A2 (Ä-11): B does not find the report -------------------------------


def test_b_finds_the_report_neither_in_the_archive_nor_through_data(
    anna: TestClient, archive: ArchiveDouble, services: Services, issuer: FakeIssuer
) -> None:
    assert _archive(anna).status_code == 201
    # In the archive itself: no default share, B has no right on the document.
    assert [d["title"] for d in archive.visible(BEN, TITLE)] == []
    assert [d["title"] for d in archive.visible(ANNA, TITLE)] == [TITLE]
    # Through DAT-10 with B's exchanged token: no hit; A herself finds it.
    reader = PaperlessReader(services.sources)
    for_ben = reader.count_documents(_caller(services, issuer, BEN), "paperless", query=TITLE)
    for_anna = reader.count_documents(_caller(services, issuer, ANNA), "paperless", query=TITLE)
    assert for_ben.total == 0
    assert for_anna.total == 1
    # No result field carries the title: neither the total, the groups, the
    # sample nor the provenance beyond the calls (DAT-14 shows Ben his calls).
    answer = for_ben.to_dict()
    invocations = answer["provenance"].pop("invocations")
    assert answer["groups"] == [] and answer["sample"] == []
    assert TITLE not in json.dumps(answer)
    # The calls hold the title only as Ben's own query argument, nothing the
    # archive returned to him.
    assert any(item["arguments"].get("query") == TITLE for item in invocations)
    for invocation in invocations:
        arguments = dict(invocation["arguments"])
        assert arguments.pop("query", TITLE) == TITLE
        assert TITLE not in json.dumps(invocation["tool"])
        assert TITLE not in json.dumps(arguments)


# --- DAT-13-A3, PLT-59-A2: cancelled means no call -------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"version": 1, "target": "paperless", "title": TITLE},
        _confirmed(confirmed=False),
        _confirmed(confirmed="true"),
        _confirmed(confirmed=1),
    ],
)
def test_without_confirmation_nothing_is_read_or_written(
    anna: TestClient,
    paperless: ToolServer,
    archive: ArchiveDouble,
    rows: list[dict[str, Any]],
    payload: dict[str, Any],
) -> None:
    response = _archive(anna, payload)
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"
    assert paperless.calls == []
    assert archive.uploads == []
    assert _data_row(rows)["result"] == "error"


@pytest.mark.parametrize(
    "payload",
    [
        _confirmed(extra=1),
        _confirmed(title=""),
        _confirmed(title=" padded "),
        _confirmed(title="x" * 129),
        _confirmed(title="zwei\nZeilen"),
        _confirmed(title=7),
        _confirmed(target="Paperless!"),
        _confirmed(target="mssql"),
        _confirmed(version=0),
        _confirmed(version=True),
        ["not", "an", "object"],
    ],
)
def test_malformed_request_is_refused_before_any_call(
    anna: TestClient, paperless: ToolServer, payload: object
) -> None:
    response = _archive(anna, payload)
    assert response.status_code == 422, response.text
    assert paperless.calls == []


# --- DAT-13-A4: audit of Data and of the target, one correlation id ------------


def test_audit_names_person_time_target_and_version_under_one_correlation_id(
    anna: TestClient, paperless: ToolServer, rows: list[dict[str, Any]]
) -> None:
    assert _archive(anna).status_code == 201
    data_row = _data_row(rows)
    assert data_row["result"] == "allowed"
    assert data_row["sub"] == ANNA
    assert data_row["effect"] == "send"
    assert data_row["time"] == "2027-01-15T08:00:00.000Z"
    assert data_row["object_ref"] == {"type": "analysis", "id": "belege-nach-typ@1"}
    assert data_row["data_class"] == "internal"
    assert data_row["correlation_id"] == CORRELATION
    validate_event({**data_row, "source_seq": 1})
    (write_row,) = [r for r in rows if r.get("operation") == "upload_document"]
    assert write_row["catalog_id"] == "paperless"
    assert write_row["effect"] == "write"
    assert write_row["result"] == "allowed"
    assert write_row["sub"] == ANNA
    assert write_row["correlation_id"] == CORRELATION
    validate_event({**write_row, "source_seq": 2})
    # The archive's tool server receives the same correlation id for its own row.
    upload = _uploads(paperless)[0]
    headers = paperless.headers[[c["name"] for c in paperless.calls].index("upload_document")]
    assert upload["arguments"]["title"] == TITLE
    assert any(h.get("X-Papaia-Correlation-Id") == CORRELATION for h in paperless.headers)
    assert headers  # the call carried headers at all
    text_of_rows = json.dumps(rows)
    for sent in paperless.headers:
        token = sent.get("Authorization", "").removeprefix("Bearer ")
        if token:
            assert token not in text_of_rows
    assert upload["arguments"]["file_base64"][:40] not in text_of_rows
    assert TITLE not in text_of_rows


# --- DAT-13-A5: no right to add documents ----------------------------------------


def test_person_without_write_right_gets_a_refusal_and_a_denied_row(
    services: Services,
    issuer: FakeIssuer,
    catalog: Path,
    archive: ArchiveDouble,
    rows: list[dict[str, Any]],
) -> None:
    dora = _signed_in(services, issuer, DORA)
    response = _archive(dora, path="/api/v1/analyses/doras-belege/archive")
    assert response.status_code == 403
    assert response.json()["code"] == "PK-ACCESS-001"
    assert archive.uploads == []
    row = _data_row(rows)
    assert (row["result"], row["error_code"]) == ("denied", "PK-ACCESS-001")
    validate_event({**row, "source_seq": 1})


def test_operator_texts_of_the_outcomes_are_the_specified_ones() -> None:
    assert text("de", "archive.no_write_right") == (
        "Kein Schreibrecht im Archiv. Der Bericht wurde nicht abgelegt. Laden Sie ihn "
        "herunter oder bitten Sie die Verwaltung des Archivs um das Schreibrecht."
    )
    assert text("de", "archive.unclear") == (
        "Ablage unklar: Das Archiv hat nicht rechtzeitig geantwortet. Der Bericht kann "
        "abgelegt sein oder nicht. Prüfen Sie im Archiv, bevor Sie erneut ablegen."
    )
    for key in ("archive.no_write_right", "archive.unclear", "archive.confirm.final"):
        assert text("en", key)
    assert "endgültig" in text("de", "archive.confirm.final")


# --- DAT-13-A6: data class above the target's limit ------------------------------


def test_class_above_the_target_is_not_offered_and_refused_with_403(
    anna: TestClient, paperless: ToolServer, archive: ArchiveDouble, rows: list[dict[str, Any]]
) -> None:
    offered = anna.get("/api/v1/analyses/vertraulich/archive", params={"version": 1})
    assert offered.status_code == 200
    assert offered.json()["targets"] == []
    assert offered.json()["offered"] is False
    response = _archive(anna, path="/api/v1/analyses/vertraulich/archive")
    assert response.status_code == 403
    assert response.json()["code"] == "PK-CLASS-001"
    assert paperless.calls == []
    assert archive.uploads == []
    row = _data_row(rows)
    assert (row["result"], row["error_code"], row["data_class"]) == (
        "denied",
        "PK-CLASS-001",
        "confidential",
    )


@pytest.mark.parametrize("upload_class", ["confidential"])
def test_a_target_admitting_the_class_is_offered(anna: TestClient) -> None:
    offered = anna.get("/api/v1/analyses/vertraulich/archive", params={"version": 1})
    assert offered.status_code == 200
    body = offered.json()
    assert body["offered"] is True
    assert [t["id"] for t in body["targets"]] == ["paperless"]
    assert body["targets"][0]["data_class_max"] == "confidential"


def test_targets_listing_checks_its_query(anna: TestClient) -> None:
    for params in ({}, {"version": "x"}, {"version": "1", "other": "2"}):
        assert anna.get(PATH, params=params).status_code == 422


# --- at most once: a late answer is not repeated -------------------------------


def test_timeout_is_not_repeated_and_answers_unclear(
    anna: TestClient,
    archive: ArchiveDouble,
    rows: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[str] = []
    original = McpTransport.call

    def late(self: McpTransport, address: str, name: str, *args: Any, **options: Any) -> Any:
        if name == "upload_document":
            attempts.append(name)
            raise ToolCallFailed(ErrorClass.UPSTREAM_UNAVAILABLE, "source_timeout")
        return original(self, address, name, *args, **options)

    monkeypatch.setattr(McpTransport, "call", late)
    response = _archive(anna)
    assert response.status_code == 504
    assert response.json()["code"] == "PK-UPSTREAM-001"
    assert attempts == ["upload_document"]
    row = _data_row(rows)
    assert (row["result"], row["error_code"]) == ("error", "PK-UPSTREAM-001")


# --- who may archive what ----------------------------------------------------------


def test_only_the_owner_archives_an_analysis(
    services: Services, issuer: FakeIssuer, catalog: Path, paperless: ToolServer
) -> None:
    ben = _signed_in(services, issuer, BEN)
    assert _archive(ben).status_code == 404
    assert ben.get(PATH, params={"version": 1}).status_code == 404
    assert _archive(ben, _confirmed(version=9)).status_code == 404
    assert paperless.calls == []


def test_a_received_token_never_writes_to_the_archive(
    services: Services, issuer: FakeIssuer, catalog: Path, paperless: ToolServer
) -> None:
    client = TestClient(create_app(services), base_url=PUBLIC)
    token = issuer.person_token(azp=STUDIO, aud="papaia-data", sub=ANNA, roles=["data-member"])
    response = client.post(PATH, json=_confirmed(), headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    assert paperless.calls == []


def test_analysis_that_cannot_be_executed_is_not_archived(
    services: Services, issuer: FakeIssuer, catalog: Path, paperless: ToolServer
) -> None:
    anna = _signed_in(services, issuer, ANNA)
    response = _archive(anna, path="/api/v1/analyses/auftraege-gesamt/archive")
    assert response.status_code == 422
    assert _uploads(paperless) == []


def test_archive_that_refuses_reading_stores_nothing(
    anna: TestClient, archive: ArchiveDouble, paperless: ToolServer
) -> None:
    paperless.deny.add(ANNA)
    response = _archive(anna)
    assert response.status_code == 403
    assert archive.uploads == []
    assert _uploads(paperless) == []


# --- what this release executes for a report ------------------------------------


def _version(kind: Any, object_id: str, content: dict[str, Any]) -> Version:
    moment = datetime(2027, 1, 15, 8, tzinfo=UTC)
    return Version(kind, object_id, 1, "geprueft", ANNA, ANNA, moment, "internal", content)


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"dimensions": ["document_type", "jahr"]}, "dimension"),
        ({"dimensions": ["jahr"]}, "dimension"),
        ({"filters": [{"field": "jahr", "op": "eq", "value": "2026"}]}, "filter"),
        ({"filters": [{"field": "document_type", "op": "lt", "value": "x"}]}, "filter"),
    ],
)
def test_plan_refuses_what_the_reference_sources_cannot_count(
    services: Services, changes: dict[str, Any], rule: str
) -> None:
    analysis = _version("analysis", "a", {**full(ANALYSIS), **changes})
    metric = _version("metric", "m", full(METRIC))
    dataset = _version("dataset", "d", full(DATASET))
    with pytest.raises(NotExecutable) as refused:
        ReferenceExecution(services.sources).plan(analysis, [(metric, dataset)])
    assert refused.value.rule == rule


def test_plan_hands_filters_of_dataset_metric_and_analysis_to_the_reader(
    services: Services,
) -> None:
    keep = {"field": "document_type", "op": "in", "value": ["Rechnung", "Vertrag"]}
    drop = {"field": "document_type", "op": "ne", "value": "Vertrag"}
    analysis = _version("analysis", "a", {**full(ANALYSIS), "filters": [keep]})
    metric = _version("metric", "m", {**full(METRIC), "fixed_filters": [drop]})
    dataset = _version("dataset", "d", full(DATASET))
    ((_, _, dimension, filters),) = ReferenceExecution(services.sources).plan(
        analysis, [(metric, dataset)]
    )
    assert dimension == "document_type"
    assert [f["operator"] for f in filters] == ["ne", "in"]


def test_report_without_dimension_shows_one_total_row(
    anna: TestClient, archive: ArchiveDouble, store: MemoryStore
) -> None:
    async def seed() -> None:
        await store.create(
            "analysis",
            "belege-gesamt",
            NewVersion(
                {**full(ANALYSIS), "dimensions": []}, "internal", ANNA, (Ref("anzahl-belege", 1),)
            ),
        )

    asyncio.run(seed())
    response = _archive(anna, path="/api/v1/analyses/belege-gesamt/archive")
    assert response.status_code == 201, response.text
    assert re.search(r"Anzahl Belege\s+gesamt\s+8", _pdf_text(archive.uploads[0]["content"]))


def test_a_write_that_may_be_repeated_is_never_called(
    services: Services, issuer: FakeIssuer, catalog_file: Path, address: str
) -> None:
    operations = [
        *archive_operations()[:2],
        operation("upload_document", "write", input_schema=UPLOAD_SCHEMA, retry="idempotent"),
    ]
    write_catalog(catalog_file, [entry("paperless", "mcp-paperless", address, operations)])
    assert services.sources.catalog.writers("upload_document") == []
    with pytest.raises(SourceError) as refused:
        services.sources.write(
            _caller(services, issuer, ANNA),
            "paperless",
            "upload_document",
            {"file_base64": "", "filename": "x.pdf"},
        )
    assert refused.value.reason == "write_not_at_most_once"
