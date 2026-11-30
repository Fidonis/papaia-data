"""Data classes of datasets, the export limit and the exports (DAT-24, DAT-35, DAT-36; F-D14).

- A1: a dataset below the class its source declares in the catalog answers
  422 `DATA-CLASS-TOO-LOW`, nothing is stored.
- A2: a source tool without a declared class gives the dataset the highest
  class of the scale.
- A3: values of the sources never reach a model: marker values read from the
  SQL source, the archive and the collections appear in the person's answers
  and nowhere else, not in the capture of the test model, the audit or the log.
- A4: an analysis above the class admitted for export is not offered for
  export, and the API answers 403 `DATA-CLASS-EXPORT` before reading anything.
- The CSV export (ZIP with `daten.csv` and `nachweis.txt`) and the exchange
  format `papaia.data-definitions/1` without values.

A5 (`data_class` of "Kennzahl abfragen") is in `test_studio_query.py`.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import socket
import threading
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from archive_double import ANALYSIS, DATASET, METRIC, NO_ARGUMENTS, TYPES, ArchiveDouble, full
from archive_double import archive_operations as paperless_operations
from definitions_double import DATASET as SQL_TEMPLATE
from definitions_double import METRIC as SQL_METRIC
from definitions_double import MemoryStore, body
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from papaia_kit import data_classes
from papaia_kit.audit import validate_event
from source_double import ToolServer, entry, operation, serve, write_catalog
from sql_double import ErpDouble, Rights
from test_reference_sources import COLLECTION_SCHEMA
from test_sql_source import sql_entry
from test_studio_query import DATASET as ERP_DATASET
from test_studio_query import _metric as erp_metric

from papaia_data.app import Services, create_app
from papaia_data.definitions.model import (
    ClassTooLow,
    InvalidDefinition,
    Ref,
    check_dataset,
    dataset_content,
    metric_content,
)
from papaia_data.definitions.store import NewVersion, StatusChange
from papaia_data.export import exchange
from papaia_data.export.bundle import UNREVIEWED
from papaia_data.health import HealthMonitor

CORRELATION = "2c4e6a8b-1d3f-4a5b-8c7d-9e0f1a2b3c4d"
ANNA = PERSON
BEN = "7d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6"
HIGHEST = data_classes.highest().id
K_SQL = "K-SQL-7B4F2E"
K_DOC = "K-DOC-3C8E1A"
K_COL = "K-COL-5D2A9F"
MARKERS = (K_SQL, K_DOC, K_COL)


def _valid(row: dict[str, Any]) -> dict[str, Any]:
    validate_event({**row, "source_seq": 1})
    return row


def _rows(rows: list[dict[str, Any]], operation_name: str) -> list[dict[str, Any]]:
    return [_valid(r) for r in rows if r["operation"] == operation_name and r["role"] == "server"]


# --- A1, A2: the class of a dataset against its source ----------------------------


@pytest.mark.parametrize(
    ("declared", "given", "stored"),
    [
        ("confidential", "confidential", "confidential"),
        ("confidential", "special", "special"),
        ("confidential", None, "confidential"),
        (None, None, HIGHEST),
        (None, HIGHEST, HIGHEST),
    ],
)
def test_the_class_of_a_dataset_is_at_least_its_source(
    declared: str | None, given: str | None, stored: str
) -> None:
    raw = body(SQL_TEMPLATE) if given is None else body(SQL_TEMPLATE, data_class=given)
    if given is None:
        del raw["data_class"]
    content = dataset_content(raw)
    assert check_dataset(content, declared) == stored
    assert content["data_class"] == stored


@pytest.mark.parametrize(("declared", "given"), [("confidential", "internal"), (None, "special")])
def test_a_class_below_the_source_is_refused(declared: str | None, given: str) -> None:
    content = dataset_content(body(SQL_TEMPLATE, data_class=given))
    with pytest.raises(ClassTooLow) as refused:
        check_dataset(content, declared)
    assert (refused.value.where, refused.value.rule) == ("data_class", "below_source")


def test_an_explicit_null_class_is_not_a_missing_one() -> None:
    with pytest.raises(InvalidDefinition):
        dataset_content(body(SQL_TEMPLATE, data_class=None))


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def catalog_file(tmp_path: Path) -> Path:
    return tmp_path / "services.json"


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def export_limit() -> str:
    return "internal"


@pytest.fixture
def services(  # noqa: PLR0913, PLR0917 - pytest passes fixtures by position
    issuer: FakeIssuer,
    clock: FakeClock,
    rows: list[dict[str, Any]],
    catalog_file: Path,
    store: MemoryStore,
    export_limit: str,
) -> Services:
    async def up() -> bool:
        return True

    wired = wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        audit=rows.append,
        catalog_file=catalog_file,
        store=store,
    )
    return Services(**{**wired.__dict__, "export_class_max": export_limit})


def _author(issuer: FakeIssuer) -> dict[str, str]:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-author"], sub=ANNA)
    return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}


def _sql_catalog(path: Path, declared: str | None) -> None:
    """The SQL source; without a class it declares another reading tool only, not `query`."""
    tools = (
        [operation("describe")]
        if declared is None
        else [operation("query", data_class_max=declared)]
    )
    address = "https://mssql.invalid/mcp"
    write_catalog(path, [entry("mcp.mssql", "mcp-mssql", address, tools, provider="mssql")])


def test_a1_dataset_below_the_declared_class_answers_422_and_stores_nothing(
    services: Services,
    issuer: FakeIssuer,
    catalog_file: Path,
    store: MemoryStore,
    rows: list[dict[str, Any]],
) -> None:
    _sql_catalog(catalog_file, "confidential")
    client = TestClient(create_app(services), base_url=PUBLIC)
    refused = client.post(
        "/api/v1/datasets",
        json={"id": "auftraege", **body(SQL_TEMPLATE, data_class="internal")},
        headers=_author(issuer),
    )
    assert refused.status_code == 422, refused.text
    answer = refused.json()
    assert (answer["code"], answer["class"], answer["status"]) == (
        "DATA-CLASS-TOO-LOW",
        "invalid_input",
        422,
    )
    assert asyncio.run(store.history("dataset", "auftraege")) == []
    (row,) = _rows(rows, "create_dataset")
    assert (row["result"], row["error_code"]) == ("error", "DATA-CLASS-TOO-LOW")
    accepted = client.post(
        "/api/v1/datasets",
        json={"id": "auftraege", **body(SQL_TEMPLATE, data_class="confidential")},
        headers=_author(issuer),
    )
    assert accepted.status_code == 201, accepted.text
    lowered = client.post(
        "/api/v1/datasets/auftraege/versions",
        json={"base_version": 1, **body(SQL_TEMPLATE, data_class="internal")},
        headers=_author(issuer),
    )
    assert (lowered.status_code, lowered.json()["code"]) == (422, "DATA-CLASS-TOO-LOW")
    assert [v.version for v in asyncio.run(store.history("dataset", "auftraege"))] == [1]


def test_a2_dataset_of_a_tool_without_a_class_gets_the_highest_class(
    services: Services, issuer: FakeIssuer, catalog_file: Path
) -> None:
    _sql_catalog(catalog_file, None)
    client = TestClient(create_app(services), base_url=PUBLIC)
    raw = body(SQL_TEMPLATE)
    del raw["data_class"]
    created = client.post(
        "/api/v1/datasets", json={"id": "auftraege", **raw}, headers=_author(issuer)
    )
    assert created.status_code == 201, created.text
    assert created.json()["data_class"] == HIGHEST
    lower = client.post(
        "/api/v1/datasets",
        json={"id": "auftraege-2", **body(SQL_TEMPLATE, data_class="confidential")},
        headers=_author(issuer),
    )
    assert (lower.status_code, lower.json()["code"]) == (422, "DATA-CLASS-TOO-LOW")


def test_a2_without_any_catalog_a_dataset_gets_the_highest_class(
    services: Services, issuer: FakeIssuer
) -> None:
    client = TestClient(create_app(services), base_url=PUBLIC)
    raw = body(SQL_TEMPLATE)
    del raw["data_class"]
    created = client.post(
        "/api/v1/datasets", json={"id": "auftraege", **raw}, headers=_author(issuer)
    )
    assert (created.status_code, created.json()["data_class"]) == (201, HIGHEST)


# --- A4 and the CSV export ----------------------------------------------------------


def _seed_archive_analyses(store: MemoryStore, *, reviewed: bool = False) -> None:
    async def seed() -> None:
        await store.create("dataset", "belege", NewVersion(full(DATASET), "internal", ANNA))
        await store.create(
            "metric",
            "anzahl-belege",
            NewVersion(full(METRIC), "internal", ANNA, (Ref("belege", 1),)),
        )
        if reviewed:
            await store.set_status(
                "metric", "anzahl-belege", 1, StatusChange("entwurf", "geprueft", "rolf")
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
        await store.create(
            "analysis",
            "belege-nach-typ",
            NewVersion(full(ANALYSIS), "internal", ANNA, (Ref("anzahl-belege", 1),)),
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


@pytest.fixture
def archive() -> ArchiveDouble:
    return ArchiveDouble()


@pytest.fixture
def paperless(services: Services, clock: FakeClock, archive: ArchiveDouble) -> ToolServer:
    return ToolServer(
        "mcp-paperless", services.sign_in.identity.keys, clock=clock, answer=archive.answer
    )


@pytest.fixture
def paperless_address(paperless: ToolServer) -> Iterator[str]:
    yield from serve(paperless)


def _reader(issuer: FakeIssuer, sub: str = ANNA) -> dict[str, str]:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-member"], sub=sub)
    return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}


@pytest.fixture
def exporting(
    services: Services, store: MemoryStore, catalog_file: Path, paperless_address: str
) -> TestClient:
    _seed_archive_analyses(store)
    write_catalog(
        catalog_file,
        [entry("paperless", "mcp-paperless", paperless_address, paperless_operations())],
    )
    return TestClient(create_app(services), base_url=PUBLIC)


def _offer(client: TestClient, issuer: FakeIssuer, analysis: str, sub: str = ANNA) -> Any:
    return client.get(
        f"/api/v1/analyses/{analysis}/export", params={"version": 1}, headers=_reader(issuer, sub)
    )


def _export(client: TestClient, issuer: FakeIssuer, analysis: str, sub: str = ANNA) -> Any:
    return client.get(
        f"/api/v1/analyses/{analysis}/export/csv",
        params={"version": 1},
        headers=_reader(issuer, sub),
    )


def test_a4_above_the_export_class_it_is_not_offered_and_answers_403(
    exporting: TestClient, issuer: FakeIssuer, paperless: ToolServer, rows: list[dict[str, Any]]
) -> None:
    offer = _offer(exporting, issuer, "vertraulich")
    assert offer.status_code == 200, offer.text
    assert offer.json() == {
        "analysis": {"id": "vertraulich", "version": 1},
        "data_class": "confidential",
        "export_class_max": "internal",
        "offered": False,
    }
    refused = _export(exporting, issuer, "vertraulich")
    assert refused.status_code == 403, refused.text
    answer = refused.json()
    assert (answer["code"], answer["class"]) == ("DATA-CLASS-EXPORT", "class_exceeded")
    # Refused before any reading of the source.
    assert paperless.calls == []
    (row,) = _rows(rows, "export_analysis")
    assert (row["result"], row["error_code"], row["data_class"]) == (
        "denied",
        "DATA-CLASS-EXPORT",
        "confidential",
    )
    assert row["object_ref"] == {"type": "analysis", "id": "vertraulich@1"}


@pytest.mark.parametrize("export_limit", ["confidential"])
def test_a_higher_limit_of_the_administration_admits_the_export(
    exporting: TestClient, issuer: FakeIssuer
) -> None:
    assert _offer(exporting, issuer, "vertraulich").json()["offered"] is True
    assert _export(exporting, issuer, "vertraulich").status_code == 200


def _unzipped(response: Any) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


def test_the_export_is_a_zip_of_csv_and_proof_from_a_fresh_reading(
    exporting: TestClient, issuer: FakeIssuer, paperless: ToolServer, rows: list[dict[str, Any]]
) -> None:
    assert _offer(exporting, issuer, "belege-nach-typ").json()["offered"] is True
    response = _export(exporting, issuer, "belege-nach-typ")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["cache-control"] == "no-store"
    assert 'filename="auswertung-belege-nach-typ-v1.zip"' in response.headers["content-disposition"]
    files = _unzipped(response)
    assert sorted(files) == ["daten.csv", "nachweis.txt"]
    data = files["daten.csv"]
    assert data.startswith(b"\xef\xbb\xbf")
    lines = data.decode("utf-8-sig").splitlines()
    assert lines[0] == "Kennzahl;Version;Prüfstatus;document_type;Wert"
    # Eight documents of the archive double, three types; read now with A's token.
    assert sorted(lines[1:]) == [
        f"Anzahl Belege;1;{UNREVIEWED};Angebot;3",
        f"Anzahl Belege;1;{UNREVIEWED};Rechnung;3",
        f"Anzahl Belege;1;{UNREVIEWED};Vertrag;2",
    ]
    proof = files["nachweis.txt"].decode("utf-8")
    assert UNREVIEWED in proof
    assert "Auswertung: belege-nach-typ, Version 1" in proof
    assert "Datenklasse: internal" in proof
    assert f"Exportiert von: {ANNA}" in proof
    assert "Quelle: paperless, Version 1.0.0" in proof
    assert {p.sub for p in paperless.principals} == {ANNA}
    (row,) = _rows(rows, "export_analysis")
    assert (row["result"], row["data_class"], row["detail"]) == (
        "allowed",
        "internal",
        {"bytes": len(response.content)},
    )
    assert "Rechnung" not in json.dumps(rows)


def test_a_reviewed_metric_is_exported_without_the_unreviewed_mark(
    services: Services,
    store: MemoryStore,
    catalog_file: Path,
    paperless_address: str,
    issuer: FakeIssuer,
) -> None:
    _seed_archive_analyses(store, reviewed=True)
    write_catalog(
        catalog_file,
        [entry("paperless", "mcp-paperless", paperless_address, paperless_operations())],
    )
    client = TestClient(create_app(services), base_url=PUBLIC)
    files = _unzipped(_export(client, issuer, "belege-nach-typ"))
    for content in files.values():
        assert UNREVIEWED not in content.decode("utf-8-sig")
    assert ";geprüft;" in files["daten.csv"].decode("utf-8-sig")


def test_a_name_from_the_source_never_becomes_a_formula(
    exporting: TestClient,
    issuer: FakeIssuer,
    archive: ArchiveDouble,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(TYPES, 1, "=HYPERLINK(1)")
    lines = _unzipped(_export(exporting, issuer, "belege-nach-typ"))["daten.csv"].decode(
        "utf-8-sig"
    )
    assert ";'=HYPERLINK(1);" in lines


def test_someone_elses_analysis_is_neither_offered_nor_exported(
    exporting: TestClient, issuer: FakeIssuer, paperless: ToolServer
) -> None:
    assert _offer(exporting, issuer, "belege-nach-typ", BEN).status_code == 404
    assert _export(exporting, issuer, "belege-nach-typ", BEN).status_code == 404
    assert paperless.calls == []


@pytest.mark.parametrize(
    "query", [{}, {"version": "x"}, {"version": 1, "extra": 1}, {"version": 0}]
)
def test_a_malformed_version_is_refused(
    exporting: TestClient, issuer: FakeIssuer, query: dict[str, Any]
) -> None:
    for path in ("export", "export/csv"):
        response = exporting.get(
            f"/api/v1/analyses/belege-nach-typ/{path}", params=query, headers=_reader(issuer)
        )
        assert response.status_code == 422, (path, response.text)


# --- the exchange format -------------------------------------------------------------


def test_the_exchange_file_holds_the_definitions_without_values(
    issuer: FakeIssuer, rows: list[dict[str, Any]], services: Services, catalog_file: Path
) -> None:
    _sql_catalog(catalog_file, "internal")
    client = TestClient(create_app(services), base_url=PUBLIC)
    author = _author(issuer)
    assert (
        client.post(
            "/api/v1/datasets", json={"id": "auftraege", **SQL_TEMPLATE}, headers=author
        ).status_code
        == 201
    )
    metric = body(SQL_METRIC)
    assert (
        client.post(
            "/api/v1/metrics", json={"id": "auftragswert", **metric}, headers=author
        ).status_code
        == 201
    )
    response = client.get("/api/v1/definitions/export", headers=_reader(issuer))
    assert response.status_code == 200, response.text
    document = response.json()
    assert document["format"] == "papaia.data-definitions/1"
    exchange.check_fields(document)
    (dataset,) = document["datasets"]
    (metric_entry,) = document["metrics"]
    assert (dataset["id"], dataset["version"], dataset["data_class"]) == (
        "auftraege",
        1,
        "internal",
    )
    assert dataset["responsible_sub"] == ANNA
    assert dataset["digest"] == exchange.digest("dataset", dataset["content"], "internal")
    assert metric_entry["content"]["dataset"] == {"id": "auftraege", "version": 1}
    text = json.dumps(document)
    for absent in ("created_by", "reviewed_by", "address", "https://", "rows", "evidence"):
        assert absent not in text
    (row,) = _rows(rows, "export_definitions")
    assert (row["result"], row["detail"]) == ("allowed", {"count": 2})


def test_a_field_outside_the_list_stops_the_exchange_file() -> None:
    with pytest.raises(exchange.FieldNotListed) as stopped:
        exchange.check_fields(
            {"format": exchange.FORMAT, "datasets": [{"id": "a", "address": "x"}]}
        )
    assert stopped.value.where == ".datasets[].address"
    with pytest.raises(exchange.FieldNotListed):
        exchange.check_fields(
            {"datasets": [{"content": {"source": {"catalog_id": "a", "secret": "x"}}}]}
        )


def test_equal_versions_have_equal_digests() -> None:
    content = dataset_content(body(SQL_TEMPLATE))
    other = dataset_content(body(SQL_TEMPLATE, title="Anders"))
    assert exchange.digest("dataset", content, "internal") == exchange.digest(
        "dataset", dict(content), "internal"
    )
    assert exchange.digest("dataset", content, "internal") != exchange.digest(
        "dataset", other, "internal"
    )
    assert exchange.digest("dataset", content, "internal") != exchange.digest(
        "dataset", content, "personal"
    )


# --- A3: no value of a source in the capture of the test model ---------------------------


class ModelCapture:
    """The test model: answers like a chat endpoint and keeps every request it receives."""

    def __init__(self) -> None:
        self.requests: list[bytes] = []
        capture = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - name of the base class
                length = int(self.headers.get("content-length", "0"))
                capture.requests.append(self.path.encode() + self.rfile.read(length))
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"choices": []}')

            def log_message(self, *_: object) -> None:
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _collections(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
    if tool == "list_collections":
        return {"collections": [K_COL, "wissen-alle"]}
    if tool == "get_collection_info":
        return {
            "status": "green",
            "points_count": 5,
            "indexed_vectors_count": 0,
            "segments_count": 1,
            "config": None,
        }
    return None


def _seed_marker_analyses(store: MemoryStore) -> None:
    collections = {
        "title": "Sammlungen",
        "source": {
            "catalog_id": "qdrant",
            "operation": "list_collections",
            "content_hash": "sha256:" + "d" * 64,
        },
        "selection": {
            "object": "collections",
            "fields": [
                {"name": "collection", "meaning": "Sammlung", "type": "string", "role": "dimension"}
            ],
            "fixed_filters": [],
        },
        "data_class": "internal",
    }

    async def seed() -> None:
        await store.create(
            "dataset", "auftraege", NewVersion(dataset_content(ERP_DATASET), "internal", ANNA)
        )
        await store.create(
            "metric",
            "auftragswert",
            NewVersion(metric_content(erp_metric()), "internal", ANNA, (Ref("auftraege", 1),)),
        )
        await store.create("dataset", "belege", NewVersion(full(DATASET), "internal", ANNA))
        await store.create(
            "metric",
            "anzahl-belege",
            NewVersion(full(METRIC), "internal", ANNA, (Ref("belege", 1),)),
        )
        await store.create(
            "analysis",
            "belege-nach-typ",
            NewVersion(full(ANALYSIS), "internal", ANNA, (Ref("anzahl-belege", 1),)),
        )
        await store.create("dataset", "sammlungen", NewVersion(full(collections), "internal", ANNA))
        counted = {
            **full(METRIC),
            "dataset": {"id": "sammlungen", "version": 1},
            "dimensions_allowed": ["collection"],
        }
        await store.create(
            "metric", "eintraege", NewVersion(counted, "internal", ANNA, (Ref("sammlungen", 1),))
        )
        per_collection = {
            **full(ANALYSIS),
            "metrics": [{"id": "eintraege", "version": 1}],
            "dimensions": ["collection"],
        }
        await store.create(
            "analysis",
            "eintraege-je-sammlung",
            NewVersion(per_collection, "internal", ANNA, (Ref("eintraege", 1),)),
        )

    asyncio.run(seed())


def test_a3_marker_values_of_the_sources_never_reach_the_test_model(  # noqa: PLR0913, PLR0917
    services: Services,
    store: MemoryStore,
    catalog_file: Path,
    clock: FakeClock,
    issuer: FakeIssuer,
    rows: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    keys = services.sign_in.identity.keys
    erp = ErpDouble(rights={ANNA: Rights(frozenset({"Nord", "Süd", "West", "Ost"}))})
    for row in erp.rows[:40]:
        row["Kanal"] = K_SQL
    archive = ArchiveDouble()
    monkeypatch.setitem(TYPES, 2, K_DOC)
    sql = ToolServer("mcp-mssql", keys, clock=clock, tools=erp.tools())
    documents = ToolServer("mcp-paperless", keys, clock=clock, answer=archive.answer)
    collections = ToolServer("mcp-qdrant", keys, clock=clock, answer=_collections)
    model = ModelCapture()
    servers = [serve(sql), serve(documents), serve(collections)]
    sql_address, paperless_address, qdrant_address = (next(s) for s in servers)
    write_catalog(
        catalog_file,
        [
            sql_entry(sql_address),
            entry("paperless", "mcp-paperless", paperless_address, paperless_operations()),
            entry(
                "qdrant",
                "mcp-qdrant",
                qdrant_address,
                [
                    operation("list_collections", input_schema=NO_ARGUMENTS),
                    operation("get_collection_info", input_schema=COLLECTION_SCHEMA),
                ],
            ),
        ],
    )
    _seed_marker_analyses(store)
    # Every connection the service opens while it reads, by address.
    opened: list[object] = []
    connect = socket.socket.connect

    def recording(self: socket.socket, address: Any) -> None:
        opened.append(address)
        connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", recording)
    caplog.set_level(logging.DEBUG)
    try:
        client = TestClient(create_app(services), base_url=PUBLIC)
        queried = client.post(
            "/api/v1/metrics/auftragswert/versions/1/query",
            json={"dimensions": ["kanal"], "filters": []},
            headers=_reader(issuer),
        )
        exported = [
            _export(client, issuer, "belege-nach-typ"),
            _export(client, issuer, "eintraege-je-sammlung"),
        ]
    finally:
        for server in servers:
            next(server, None)
        model.close()
    # The markers went through Data to the person: the reading really happened.
    assert queried.status_code == 200, queried.text
    assert K_SQL in queried.text
    assert [r.status_code for r in exported] == [200, 200]
    answers = b"".join(b"".join(_unzipped(r).values()) for r in exported).decode(
        "utf-8-sig", "replace"
    )
    assert K_DOC in answers and K_COL in answers
    # The capture of the test model: no request at all, so zero marker hits.
    captured = b"".join(model.requests).decode("utf-8", "replace")
    assert [m for m in MARKERS if m in captured] == []
    assert model.requests == []
    # Only the three sources were contacted.
    ports = {
        int(a.rsplit(":", 1)[1].split("/")[0])
        for a in (sql_address, paperless_address, qdrant_address)
    }
    assert {a[1] for a in opened if isinstance(a, tuple)} <= ports
    # Neither the audit rows nor the log hold a value of a source.
    kept = json.dumps(rows) + caplog.text
    assert [m for m in MARKERS if m in kept] == []
