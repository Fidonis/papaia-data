"""Paperless and Qdrant as reference sources (DAT-10, DAT-11; d&a 1.5, 1.18).

The archive and the collection are read with the person's exchanged token and
only through the tools their catalog entries declare. Each count carries its
provenance. The doubles answer per person as the tool servers do: Anna sees
K-DOC and the collection K-COL, Ben sees neither, Cem sees no collection.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from evidence_double import MemoryEvidence
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from papaia_kit.errors import ErrorClass
from source_double import ToolServer, entry, operation, serve, write_catalog
from starlette.requests import Request

from papaia_data.app import Services, create_app
from papaia_data.authz import RULES, Caller
from papaia_data.health import HealthMonitor
from papaia_data.sources import (
    PAGE_SIZE,
    ROW_LIMIT,
    Count,
    PaperlessReader,
    QdrantReader,
    Readings,
    SourceError,
)
from papaia_data.sources.protection import Limits, SourceSetting

CORRELATION = "0b7e5d3c-2a19-4f68-9e4d-3c2b1a0f9e8d"
ANNA = PERSON
BEN = "7d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6"
CEM = "c3e4f5a6-b7c8-4d9e-8f01-a2b3c4d5e6f7"
_LIST = next(rule for rule in RULES if rule.operation == "list_sources")

TYPES = {1: "Rechnung", 2: "Angebot", 3: "Lieferschein", 4: "Vertrag"}
K_DOC = 4
DOCUMENTS = [
    {
        "id": number,
        "title": "KANARIE-DOC-7F3A" if number == K_DOC else f"Beleg {number:03d}",
        "document_type": (number - 1) % 4 + 1,
        "correspondent": None,
        "tags": [],
    }
    for number in range(1, 141)
]
COLLECTIONS = {"wissen-alle": 50, "wissen-anna": 50}
VISIBLE_COLLECTIONS = {ANNA: ["wissen-alle", "wissen-anna"], BEN: ["wissen-alle"], CEM: []}

PAGING_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": ["string", "null"], "maxLength": 200},
        "page": {"type": "integer", "minimum": 1},
        "page_size": {"type": "integer", "minimum": 1},
        "ordering": {"type": ["string", "null"]},
    },
    "additionalProperties": False,
}
NO_ARGUMENTS = {"type": "object", "additionalProperties": False}
COLLECTION_SCHEMA = {
    "type": "object",
    "properties": {"collection": {"type": "string", "maxLength": 255}},
    "required": ["collection"],
    "additionalProperties": False,
}

type Answer = Callable[[str, str, dict[str, Any]], dict[str, Any] | None]


def _visible(sub: str) -> list[dict[str, Any]]:
    """What the archive shows the person: K-DOC only to Anna (no default shares)."""
    return [doc for doc in DOCUMENTS if doc["id"] != K_DOC or sub == ANNA]


def archive(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """The archive's answers as `paperless-mcp-rbac` gives them (Paperless list pages)."""
    if tool == "list_document_types":
        results = [{"id": key, "name": name} for key, name in TYPES.items()]
        return {"count": len(results), "next": None, "previous": None, "results": results}
    if tool == "search_documents":
        docs = _visible(sub)
        page, size = arguments["page"], min(arguments["page_size"], 100)
        chunk = docs[(page - 1) * size : page * size]
        if page > 1 and not chunk:
            return None
        more = page * size < len(docs)
        return {
            "count": len(docs),
            "next": f"/api/documents/?page={page + 1}" if more else None,
            "previous": None,
            "results": chunk,
        }
    return None


def collection(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """The collection's answers as `qdrant-mcp-rbac` gives them."""
    visible = VISIBLE_COLLECTIONS.get(sub, [])
    if tool == "list_collections":
        return {"collections": visible}
    if tool == "get_collection_info":
        if arguments["collection"] not in visible:
            return None
        return {
            "status": "green",
            "points_count": COLLECTIONS[arguments["collection"]],
            "indexed_vectors_count": 0,
            "segments_count": 1,
            "config": None,
        }
    return None


def _direct_paperless(sub: str, type_name: str | None = None) -> dict[str | None, int]:
    """The direct query: what the archive itself counts for the person."""
    counts: dict[str | None, int] = {}
    for doc in _visible(sub):
        name = TYPES[doc["document_type"]]
        if type_name in (None, name):
            counts[name] = counts.get(name, 0) + 1
    return counts


def _routed(answers: dict[str, Answer], name: str) -> Answer:
    """The answer of `name` as the test has set it at the time of the call."""

    def answer(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        return answers[name](sub, tool, arguments)

    return answer


# --- fixtures -----------------------------------------------------------------


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def catalog_file(tmp_path: Path) -> Path:
    return tmp_path / "services.json"


@pytest.fixture
def services(
    issuer: FakeIssuer, clock: FakeClock, rows: list[dict[str, Any]], catalog_file: Path
) -> Services:
    async def up() -> bool:
        return True

    return wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        audit=rows.append,
        catalog_file=catalog_file,
    )


@pytest.fixture
def answers() -> dict[str, Answer]:
    return {"paperless": archive, "qdrant": collection}


@pytest.fixture
def paperless(services: Services, clock: FakeClock, answers: dict[str, Answer]) -> ToolServer:
    return ToolServer(
        "mcp-paperless",
        services.sign_in.identity.keys,
        clock=clock,
        answer=_routed(answers, "paperless"),
    )


@pytest.fixture
def qdrant(services: Services, clock: FakeClock, answers: dict[str, Answer]) -> ToolServer:
    return ToolServer(
        "mcp-qdrant",
        services.sign_in.identity.keys,
        clock=clock,
        answer=_routed(answers, "qdrant"),
    )


@pytest.fixture
def addresses(paperless: ToolServer, qdrant: ToolServer) -> Iterator[tuple[str, str]]:
    archive_address = serve(paperless)
    collection_address = serve(qdrant)
    yield next(archive_address), next(collection_address)
    for served in (archive_address, collection_address):
        next(served, None)


@pytest.fixture
def paperless_operations() -> list[dict[str, Any]]:
    return [
        operation("search_documents", input_schema=PAGING_SCHEMA),
        operation("list_document_types", input_schema=NO_ARGUMENTS),
        operation("upload_document", "write"),
    ]


@pytest.fixture
def catalog(
    catalog_file: Path, addresses: tuple[str, str], paperless_operations: list[dict[str, Any]]
) -> Path:
    archive_address, collection_address = addresses
    write_catalog(
        catalog_file,
        [
            entry("paperless", "mcp-paperless", archive_address, paperless_operations),
            entry(
                "qdrant",
                "mcp-qdrant",
                collection_address,
                [
                    operation("list_collections", input_schema=NO_ARGUMENTS),
                    operation("get_collection_info", input_schema=COLLECTION_SCHEMA),
                ],
            ),
        ],
    )
    return catalog_file


@pytest.fixture
def documents(services: Services) -> PaperlessReader:
    return PaperlessReader(services.sources)


@pytest.fixture
def entries(services: Services) -> QdrantReader:
    return QdrantReader(services.sources)


def _caller(services: Services, issuer: FakeIssuer, sub: str) -> Caller:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, sub=sub, roles=["data-member"])
    headers = {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/sources",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    return services.access.check(Request(scope), _LIST)


def _groups(count: Count) -> dict[str | None, int]:
    return {group.value: group.count for group in count.groups}


def _tools(server: ToolServer) -> list[str]:
    return [call["name"] for call in server.calls]


# --- DAT-10: archive ----------------------------------------------------------


def test_count_per_document_type_matches_the_direct_query_per_person(
    services: Services, issuer: FakeIssuer, documents: PaperlessReader, catalog: Path
) -> None:
    """DAT-10-A1: A and B each match the direct query; they differ by K-DOC."""
    anna = documents.count_documents(
        _caller(services, issuer, ANNA), "paperless", dimension="document_type"
    )
    ben = documents.count_documents(
        _caller(services, issuer, BEN), "paperless", dimension="document_type"
    )
    assert _groups(anna) == _direct_paperless(ANNA)
    assert _groups(ben) == _direct_paperless(BEN)
    assert (anna.total, ben.total) == (140, 139)
    assert anna.total - ben.total == 1
    assert _groups(anna)["Vertrag"] - _groups(ben)["Vertrag"] == 1
    assert anna.dimension == "document_type"


def test_ben_cannot_find_annas_document_by_its_document_type(
    services: Services, issuer: FakeIssuer, documents: PaperlessReader, catalog: Path
) -> None:
    """DAT-10-A2, DAT-13-A2 style: K-DOC is in neither B's count nor B's sample."""
    contract = [{"field": "document_type", "operator": "eq", "value": "Vertrag"}]
    anna = documents.count_documents(_caller(services, issuer, ANNA), "paperless", filters=contract)
    ben = documents.count_documents(_caller(services, issuer, BEN), "paperless", filters=contract)
    assert (anna.total, ben.total) == (35, 34)
    assert K_DOC in [item["id"] for item in anna.sample]
    assert K_DOC not in [item["id"] for item in ben.sample]
    assert "KANARIE-DOC-7F3A" not in repr(ben.to_dict())
    assert all(item["document_type"] == "Vertrag" for item in ben.sample)


def test_count_without_filter_reads_every_page(
    *,
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    paperless: ToolServer,
    catalog: Path,
    rows: list[dict[str, Any]],
) -> None:
    """DAT-10-A3: more documents than one page; the count is the full visible total."""
    count = documents.count_documents(_caller(services, issuer, ANNA), "paperless")
    assert count.total == len(DOCUMENTS)
    assert count.groups == ()
    searches = [call["arguments"] for call in paperless.calls if call["name"] == "search_documents"]
    assert searches == [
        {"page": 1, "page_size": PAGE_SIZE, "ordering": "id"},
        {"page": 2, "page_size": PAGE_SIZE, "ordering": "id"},
    ]
    # Every page is one audited call of the person, never one for the whole run.
    calls = [row for row in rows if row.get("role") == "caller"]
    assert [row["operation"] for row in calls] == [
        "list_document_types",
        "search_documents",
        "search_documents",
    ]
    assert {(row["sub"], row["result"]) for row in calls} == {(ANNA, "allowed")}


def test_count_carries_its_provenance(
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    catalog: Path,
    clock: FakeClock,
) -> None:
    count = documents.count_documents(
        _caller(services, issuer, ANNA), "paperless", query="Beleg", dimension="document_type"
    )
    provenance = count.to_dict()["provenance"]
    (raw,) = [e for e in _catalog_entries(catalog) if e["id"] == "paperless"]
    assert provenance == {
        "catalog_id": "paperless",
        "entry_version": "1.0.0",
        "content_hash": raw["content_hash"],
        "operations": ["list_document_types", "search_documents"],
        "calls": 3,
        "invocations": [
            {"tool": "list_document_types", "arguments": {}},
            {
                "tool": "search_documents",
                "arguments": {
                    "page": 1,
                    "page_size": PAGE_SIZE,
                    "ordering": "id",
                    "query": "Beleg",
                },
            },
            {
                "tool": "search_documents",
                "arguments": {
                    "page": 2,
                    "page_size": PAGE_SIZE,
                    "ordering": "id",
                    "query": "Beleg",
                },
            },
        ],
        "rows_read": 140,
        "complete": True,
        "evidence_id": None,
        "sub": ANNA,
        "correlation_id": CORRELATION,
        "as_of": provenance["as_of"],
    }
    assert provenance["as_of"].endswith("Z")
    assert count.to_dict()["total"] == count.total


def test_query_is_passed_as_the_declared_argument(
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    paperless: ToolServer,
    catalog: Path,
) -> None:
    documents.count_documents(_caller(services, issuer, ANNA), "paperless", query="Beleg")
    first = next(call for call in paperless.calls if call["name"] == "search_documents")
    assert first["arguments"] == {
        "query": "Beleg",
        "page": 1,
        "page_size": PAGE_SIZE,
        "ordering": "id",
    }


def test_more_documents_than_the_row_limit_give_no_number(
    *,
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    paperless: ToolServer,
    catalog: Path,
    answers: dict[str, Answer],
) -> None:
    def huge(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        answer = archive(sub, tool, arguments)
        if tool == "search_documents" and answer is not None:
            answer["count"] = ROW_LIMIT + 1
        return answer

    answers["paperless"] = huge
    with pytest.raises(SourceError) as refused:
        documents.count_documents(_caller(services, issuer, ANNA), "paperless")
    assert (refused.value.error_class, refused.value.reason) == (
        ErrorClass.INVALID_INPUT,
        "result_incomplete",
    )
    # The first page tells; no further page is read.
    assert _tools(paperless).count("search_documents") == 1


def test_archive_changed_while_reading_gives_no_number(
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    catalog: Path,
    answers: dict[str, Answer],
) -> None:
    def shrinking(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        answer = archive(sub, tool, arguments)
        if tool == "search_documents" and answer is not None and arguments["page"] == 2:
            answer["results"] = answer["results"][:-5]
        return answer

    answers["paperless"] = shrinking
    with pytest.raises(SourceError) as refused:
        documents.count_documents(_caller(services, issuer, ANNA), "paperless")
    assert (refused.value.error_class, refused.value.reason) == (
        ErrorClass.CONFLICT,
        "source_changed_while_reading",
    )


@pytest.mark.parametrize(
    "broken",
    [
        {"count": 1, "next": None, "results": "not a list"},
        {"count": 1, "next": None, "results": [{"id": "1", "document_type": 1, "title": "x"}]},
        {"count": 1, "next": None, "results": [{"id": 1, "document_type": True, "title": "x"}]},
        {"count": 1, "next": None, "results": [{"id": 1, "document_type": 1, "title": "x" * 300}]},
        {"count": 1, "next": None, "results": [{"id": 1, "document_type": 1, "title": "a\x00b"}]},
        {"count": -1, "next": None, "results": []},
        {"next": None, "results": []},
    ],
)
def test_malformed_archive_answer_is_a_changed_source(
    *,
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    catalog: Path,
    answers: dict[str, Answer],
    broken: dict[str, Any],
) -> None:
    def answer(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        return broken if tool == "search_documents" else archive(sub, tool, arguments)

    answers["paperless"] = answer
    with pytest.raises(SourceError) as refused:
        documents.count_documents(_caller(services, issuer, ANNA), "paperless")
    assert (refused.value.error_class, refused.value.reason) == (
        ErrorClass.CONTRACT_MISMATCH,
        "source_answer",
    )


def test_type_the_person_cannot_see_is_shown_without_its_name(
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    catalog: Path,
    answers: dict[str, Answer],
) -> None:
    def hidden_type(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        answer = archive(sub, tool, arguments)
        if tool == "list_document_types" and answer is not None:
            answer["results"] = [item for item in answer["results"] if item["id"] != 4]
        return answer

    answers["paperless"] = hidden_type
    count = documents.count_documents(
        _caller(services, issuer, BEN), "paperless", dimension="document_type"
    )
    assert _groups(count)[None] == 34
    assert "Vertrag" not in _groups(count)


@pytest.mark.parametrize(
    "operations",
    [
        [operation("search_documents", input_schema=PAGING_SCHEMA)],
        [operation("list_document_types", input_schema=NO_ARGUMENTS)],
    ],
)
def test_only_declared_tools_are_called(
    *,
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    paperless: ToolServer,
    catalog_file: Path,
    addresses: tuple[str, str],
    operations: list[dict[str, Any]],
) -> None:
    write_catalog(catalog_file, [entry("paperless", "mcp-paperless", addresses[0], operations)])
    with pytest.raises(SourceError) as refused:
        documents.count_documents(
            _caller(services, issuer, ANNA), "paperless", dimension="document_type"
        )
    assert (refused.value.error_class, refused.value.reason) == (
        ErrorClass.CONTRACT_MISMATCH,
        "source_changed",
    )
    declared = {op["name"] for op in operations}
    assert set(_tools(paperless)) <= declared


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({"dimension": "title"}, "unknown_dimension"),
        ({"filters": [{"field": "title", "operator": "eq", "value": "x"}]}, "unknown_field"),
        ({"filters": [{"field": "document_type", "operator": "like", "value": "x"}]}, "operator"),
        ({"filters": [{"field": "document_type", "operator": "eq", "value": 4}]}, "value"),
        ({"filters": [{"field": "document_type", "operator": "eq", "value": ""}]}, "value"),
        ({"filters": [{"field": "document_type", "operator": "in", "value": "x"}]}, "value"),
        ({"filters": [{"field": "document_type", "operator": "eq"}]}, "filter_shape"),
        (
            {"filters": [{"field": "document_type", "operator": "eq", "value": "x", "or": 1}]},
            "filter_shape",
        ),
        ({"filters": "document_type"}, "filters"),
        ({"query": "a\nb"}, "query"),
        ({"query": "x" * 201}, "query"),
    ],
)
def test_invalid_selection_is_refused_before_any_call(
    *,
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    paperless: ToolServer,
    catalog: Path,
    arguments: dict[str, Any],
    reason: str,
) -> None:
    with pytest.raises(SourceError) as refused:
        documents.count_documents(_caller(services, issuer, ANNA), "paperless", **arguments)
    assert (refused.value.error_class, refused.value.reason) == (ErrorClass.INVALID_INPUT, reason)
    assert paperless.calls == []


def test_person_without_access_to_the_archive_gets_no_number(
    services: Services,
    issuer: FakeIssuer,
    documents: PaperlessReader,
    paperless: ToolServer,
    catalog: Path,
) -> None:
    paperless.deny.add(CEM)
    with pytest.raises(SourceError) as refused:
        documents.count_documents(_caller(services, issuer, CEM), "paperless")
    assert refused.value.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND
    assert refused.value.status == 403


# --- DAT-11: collection -------------------------------------------------------


def test_entries_per_collection_match_the_direct_query_per_person(
    services: Services, issuer: FakeIssuer, entries: QdrantReader, catalog: Path
) -> None:
    """DAT-11-A1: A sees both collections with a number, B only the shared one."""
    anna = entries.count_entries(_caller(services, issuer, ANNA), "qdrant", dimension="collection")
    ben = entries.count_entries(_caller(services, issuer, BEN), "qdrant", dimension="collection")
    assert _groups(anna) == {"wissen-alle": 50, "wissen-anna": 50}
    assert _groups(ben) == {"wissen-alle": 50}
    assert (anna.total, ben.total) == (100, 50)
    assert anna.provenance.operations == ("get_collection_info", "list_collections")


def test_search_via_qdrant_respects_collection_rights(
    services: Services,
    issuer: FakeIssuer,
    entries: QdrantReader,
    qdrant: ToolServer,
    catalog: Path,
) -> None:
    """B filtering on K-COL gets no number and no call for K-COL is made."""
    only_k_col = [{"field": "collection", "operator": "eq", "value": "wissen-anna"}]
    anna = entries.count_entries(_caller(services, issuer, ANNA), "qdrant", filters=only_k_col)
    assert anna.total == 50
    qdrant.calls.clear()
    with pytest.raises(SourceError) as refused:
        entries.count_entries(_caller(services, issuer, BEN), "qdrant", filters=only_k_col)
    assert refused.value.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND
    assert qdrant.calls == [{"name": "list_collections", "arguments": {}}]


def test_person_without_any_collection_gets_no_access_and_no_server_error(
    services: Services, issuer: FakeIssuer, entries: QdrantReader, catalog: Path
) -> None:
    """DAT-11-A2 as DAT-06-A3: C gets "no access in the source", no data, no 5xx."""
    with pytest.raises(SourceError) as refused:
        entries.count_entries(_caller(services, issuer, CEM), "qdrant", dimension="collection")
    assert refused.value.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND
    assert refused.value.status == 403


def test_collection_the_source_refuses_gives_no_number(
    services: Services,
    issuer: FakeIssuer,
    entries: QdrantReader,
    catalog: Path,
    answers: dict[str, Answer],
) -> None:
    def revoked(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        if tool == "list_collections":
            return {"collections": ["wissen-alle", "wissen-anna"]}
        return collection(sub, tool, arguments)

    answers["qdrant"] = revoked
    with pytest.raises(SourceError) as refused:
        entries.count_entries(_caller(services, issuer, BEN), "qdrant")
    assert refused.value.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND


@pytest.mark.parametrize(
    "broken",
    [
        {"collections": "wissen-alle"},
        {"collections": ["wissen alle"]},
        {"collections": ["x" * 256]},
        {"collections": ["wissen-alle", "wissen-alle"]},
        {},
    ],
)
def test_malformed_collection_list_is_a_changed_source(
    *,
    services: Services,
    issuer: FakeIssuer,
    entries: QdrantReader,
    catalog: Path,
    answers: dict[str, Answer],
    broken: dict[str, Any],
) -> None:
    def answer(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        return broken if tool == "list_collections" else collection(sub, tool, arguments)

    answers["qdrant"] = answer
    with pytest.raises(SourceError) as refused:
        entries.count_entries(_caller(services, issuer, ANNA), "qdrant")
    assert (refused.value.error_class, refused.value.reason) == (
        ErrorClass.CONTRACT_MISMATCH,
        "source_answer",
    )


@pytest.mark.parametrize("points", [None, -1, "50", True])
def test_malformed_point_count_is_a_changed_source(
    *,
    services: Services,
    issuer: FakeIssuer,
    entries: QdrantReader,
    catalog: Path,
    answers: dict[str, Answer],
    points: object,
) -> None:
    def answer(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        result = collection(sub, tool, arguments)
        if tool == "get_collection_info" and result is not None:
            result["points_count"] = points
        return result

    answers["qdrant"] = answer
    with pytest.raises(SourceError) as refused:
        entries.count_entries(_caller(services, issuer, ANNA), "qdrant")
    assert refused.value.reason == "source_answer"


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({"dimension": "document_type"}, "unknown_dimension"),
        (
            {"filters": [{"field": "document_type", "operator": "eq", "value": "x"}]},
            "unknown_field",
        ),
        ({"filters": [{"field": "collection", "operator": "in", "value": []}]}, "value"),
    ],
)
def test_invalid_collection_selection_is_refused_before_any_call(
    *,
    services: Services,
    issuer: FakeIssuer,
    entries: QdrantReader,
    qdrant: ToolServer,
    catalog: Path,
    arguments: dict[str, Any],
    reason: str,
) -> None:
    with pytest.raises(SourceError) as refused:
        entries.count_entries(_caller(services, issuer, ANNA), "qdrant", **arguments)
    assert (refused.value.error_class, refused.value.reason) == (ErrorClass.INVALID_INPUT, reason)
    assert qdrant.calls == []


def test_collection_filters_exclude_and_select(
    services: Services, issuer: FakeIssuer, entries: QdrantReader, catalog: Path
) -> None:
    anna = _caller(services, issuer, ANNA)
    without = [{"field": "collection", "operator": "ne", "value": "wissen-anna"}]
    both = [{"field": "collection", "operator": "in", "value": ["wissen-alle", "wissen-anna"]}]
    assert entries.count_entries(anna, "qdrant", filters=without).total == 50
    assert entries.count_entries(anna, "qdrant", filters=both).total == 100


def _catalog_entries(path: Path) -> list[dict[str, Any]]:
    return list(json.loads(path.read_text(encoding="utf-8"))["services"])


# --- DAT-04, DAT-07: provenance on every number, no shared result -------------


@pytest.fixture
def readings(services: Services) -> Readings:
    return Readings(services.sources, services.evidence)


def _count(readings: Readings, caller: Caller, entry_id: str, selection: Any) -> Count:
    return asyncio.run(readings.count(caller, entry_id, selection))


def _stored(services: Services) -> MemoryEvidence:
    assert isinstance(services.evidence, MemoryEvidence)
    return services.evidence


def _subs(server: ToolServer) -> list[str]:
    return [principal.sub for principal in server.principals]


def test_ben_never_receives_annas_cached_result(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    paperless: ToolServer,
    catalog: Path,
) -> None:
    """DAT-07-A2: identical parameters right after Anna; Ben's own call, own token, own view."""
    selection = {"dimension": "document_type"}
    anna = _count(readings, _caller(services, issuer, ANNA), "paperless", selection)
    calls_of_anna = len(paperless.calls)
    ben = _count(readings, _caller(services, issuer, BEN), "paperless", selection)
    # Ben's reading went to the source again, as Ben, page by page.
    assert len(paperless.calls) == 2 * calls_of_anna
    assert set(_subs(paperless)[:calls_of_anna]) == {ANNA}
    assert set(_subs(paperless)[calls_of_anna:]) == {BEN}
    assert (anna.total, ben.total) == (140, 139)
    assert ben.provenance.sub == BEN
    assert ben.provenance.evidence_id != anna.provenance.evidence_id
    assert "KANARIE-DOC-7F3A" not in json.dumps(ben.to_dict())
    # Not even per person: Anna's second reading calls the source once more.
    _count(readings, _caller(services, issuer, ANNA), "paperless", selection)
    assert len(paperless.calls) == 3 * calls_of_anna


def test_every_number_carries_an_evidence_id(
    services: Services, issuer: FakeIssuer, readings: Readings, catalog: Path
) -> None:
    """F-D08: the total and every group name the evidence they come from."""
    count = _count(readings, _caller(services, issuer, ANNA), "qdrant", {"dimension": "collection"})
    shown = count.to_dict()
    evidence_id = shown["evidence_id"]
    assert evidence_id == count.provenance.evidence_id
    assert UUID(evidence_id).version == 4
    assert [group["evidence_id"] for group in shown["groups"]] == [evidence_id, evidence_id]
    assert shown["provenance"]["evidence_id"] == evidence_id
    assert shown["provenance"]["complete"] is True
    assert shown["provenance"]["rows_read"] == 2
    # The call as the tool server takes it, for the repetition as a direct query (DAT-04-A2).
    assert shown["provenance"]["invocations"] == [
        {"tool": "list_collections", "arguments": {}},
        {"tool": "get_collection_info", "arguments": {"collection": "wissen-alle"}},
        {"tool": "get_collection_info", "arguments": {"collection": "wissen-anna"}},
    ]


def test_evidence_keeps_no_result_no_sample_and_no_marker(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    catalog: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """DAT-04-A5, DAT-07-A1: the stored evidence holds neither rows nor marker values."""
    caplog.set_level(logging.DEBUG)
    anna = _caller(services, issuer, ANNA)
    documents = _count(
        readings,
        anna,
        "paperless",
        {
            "dimension": "document_type",
            "filters": [{"field": "document_type", "operator": "eq", "value": "Vertrag"}],
            "query": "KANARIE-DOC-7F3A",
        },
    )
    collections = _count(
        readings,
        anna,
        "qdrant",
        {"filters": [{"field": "collection", "operator": "eq", "value": "wissen-anna"}]},
    )
    assert K_DOC in [item["id"] for item in documents.sample]
    stored = _stored(services).dump()
    assert len(json.loads(stored)) == 2
    for marker in ("KANARIE-DOC-7F3A", "wissen-anna", "Vertrag", "Beleg"):
        assert marker not in stored
        assert marker not in caplog.text
    for key in ("sample", "groups", "total", "title"):
        assert f'"{key}"' not in stored
    record = asyncio.run(services.evidence.get(collections.provenance.evidence_id))
    assert record is not None
    assert record.to_dict()["selection"]["filters"] == [
        {
            "field": "collection",
            "operator": "eq",
            "values": ["sha256:" + hashlib.sha256(b"wissen-anna").hexdigest()],
        }
    ]


def test_incomplete_reading_gives_no_number_and_its_evidence_says_so(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    catalog: Path,
    answers: dict[str, Answer],
) -> None:
    """DAT-04-A4: more rows than the limit; no number, the evidence notes `complete: false`."""

    def huge(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        answer = archive(sub, tool, arguments)
        if tool == "search_documents" and answer is not None:
            answer["count"] = ROW_LIMIT + 1
        return answer

    answers["paperless"] = huge
    with pytest.raises(SourceError) as refused:
        _count(readings, _caller(services, issuer, ANNA), "paperless", {})
    assert refused.value.reason == "result_incomplete"
    evidence_id = refused.value.evidence_id
    assert evidence_id is not None
    record = asyncio.run(services.evidence.get(evidence_id))
    assert record is not None
    assert (record.complete, record.sub) == (False, ANNA)
    assert record.to_dict()["complete"] is False


def test_selection_with_unknown_fields_is_refused_before_any_call(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    paperless: ToolServer,
    catalog: Path,
) -> None:
    for selection in ({"dimension": None, "sort": "id"}, ["document_type"], {"query": 4}):
        with pytest.raises(SourceError) as refused:
            _count(readings, _caller(services, issuer, ANNA), "paperless", selection)
        assert refused.value.error_class is ErrorClass.INVALID_INPUT
    with pytest.raises(SourceError):
        _count(readings, _caller(services, issuer, ANNA), "qdrant", {"query": "x"})
    assert paperless.calls == []
    assert _stored(services).dump() == "[]"


def _bearer(issuer: FakeIssuer, sub: str) -> dict[str, str]:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, sub=sub, roles=["data-member"])
    return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}


def test_evidence_is_shown_to_its_person_only(
    services: Services, issuer: FakeIssuer, readings: Readings, catalog: Path
) -> None:
    """DAT-04-A1 (Data side): every field filled; another person gets "not there"."""
    count = _count(readings, _caller(services, issuer, ANNA), "paperless", {"query": "Beleg"})
    evidence_id = count.provenance.evidence_id
    client = TestClient(create_app(services), base_url=PUBLIC)
    shown = client.get(f"/api/v1/evidence/{evidence_id}", headers=_bearer(issuer, ANNA))
    assert shown.status_code == 200
    assert shown.headers["cache-control"] == "no-store"
    body = shown.json()
    assert body["format"] == "papaia-data.evidence/1"
    assert all(value is not None for value in body["evidence"].values())
    assert body["evidence"]["id"] == evidence_id
    assert body["evidence"]["operations"] == ["list_document_types", "search_documents"]
    other = client.get(f"/api/v1/evidence/{evidence_id}", headers=_bearer(issuer, BEN))
    unknown = client.get(f"/api/v1/evidence/{uuid4()}", headers=_bearer(issuer, BEN))
    assert other.status_code == unknown.status_code == 403
    assert other.json()["code"] == unknown.json()["code"] == "PK-ACCESS-001"
    malformed = client.get("/api/v1/evidence/x'1", headers=_bearer(issuer, ANNA))
    assert malformed.status_code == 422


def test_sample_is_read_fresh_with_the_viewers_token(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    paperless: ToolServer,
    catalog: Path,
) -> None:
    """DAT-04-A3: at most 20 rows, fetched on opening as the viewer; never stored."""
    selection = {"filters": [{"field": "document_type", "operator": "eq", "value": "Vertrag"}]}
    anna = _count(readings, _caller(services, issuer, ANNA), "paperless", selection)
    ben = _count(readings, _caller(services, issuer, BEN), "paperless", selection)
    client = TestClient(create_app(services), base_url=PUBLIC)

    def sample(evidence_id: str | None, sub: str, chosen: Any = selection) -> Any:
        return client.post(
            f"/api/v1/evidence/{evidence_id}/sample",
            json={"selection": chosen},
            headers=_bearer(issuer, sub),
        )

    paperless.calls.clear()
    paperless.principals.clear()
    own = sample(anna.provenance.evidence_id, ANNA)
    assert own.status_code == 200
    assert own.headers["cache-control"] == "no-store"
    rows = own.json()["rows"]
    assert 0 < len(rows) <= 20
    assert K_DOC in [row["id"] for row in rows]
    assert set(_subs(paperless)) == {ANNA}
    paperless.principals.clear()
    bens = sample(ben.provenance.evidence_id, BEN)
    assert bens.status_code == 200
    assert "KANARIE-DOC-7F3A" not in bens.text
    assert set(_subs(paperless)) == {BEN}
    paperless.calls.clear()
    foreign = sample(anna.provenance.evidence_id, BEN)
    assert foreign.status_code == 403
    assert paperless.calls == []
    other = sample(
        anna.provenance.evidence_id,
        ANNA,
        {"filters": [{"field": "document_type", "operator": "eq", "value": "Angebot"}]},
    )
    assert other.status_code == 422
    unknown_field = client.post(
        f"/api/v1/evidence/{anna.provenance.evidence_id}/sample",
        json={"selection": selection, "limit": 500},
        headers=_bearer(issuer, ANNA),
    )
    assert unknown_field.status_code == 422
    assert paperless.calls == []
    assert "KANARIE-DOC-7F3A" not in _stored(services).dump()


def _sample(
    client: TestClient, issuer: FakeIssuer, evidence_id: str | None, sub: str, chosen: Any
) -> Any:
    return client.post(
        f"/api/v1/evidence/{evidence_id}/sample",
        json={"selection": chosen},
        headers=_bearer(issuer, sub),
    )


def test_sample_reads_twenty_rows_at_the_source_not_the_whole_reading(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    paperless: ToolServer,
    catalog: Path,
) -> None:
    """d&a 1.8 way b: the sample asks the archive for at most 20 documents."""
    count = _count(readings, _caller(services, issuer, ANNA), "paperless", {})
    client = TestClient(create_app(services), base_url=PUBLIC)
    paperless.calls.clear()
    shown = _sample(client, issuer, count.provenance.evidence_id, ANNA, {})
    assert shown.status_code == 200
    assert [row["id"] for row in shown.json()["rows"]] == list(range(1, 21))
    searches = [call for call in paperless.calls if call["name"] == "search_documents"]
    assert [call["arguments"]["page_size"] for call in searches] == [20]


def test_sample_of_an_incomplete_reading_still_gives_rows(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    catalog: Path,
    answers: dict[str, Answer],
) -> None:
    """DAT-04-A3 with DAT-04-A4: a reading beyond the limit has no number but a sample."""

    def huge(sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        answer = archive(sub, tool, arguments)
        if tool == "search_documents" and answer is not None:
            answer["count"] = ROW_LIMIT + 1
        return answer

    answers["paperless"] = huge
    with pytest.raises(SourceError) as refused:
        _count(readings, _caller(services, issuer, ANNA), "paperless", {})
    client = TestClient(create_app(services), base_url=PUBLIC)
    shown = _sample(client, issuer, refused.value.evidence_id, ANNA, {})
    assert shown.status_code == 200
    assert len(shown.json()["rows"]) == 20


def test_sample_with_a_filter_holds_only_matching_documents(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    catalog: Path,
) -> None:
    selection = {
        "dimension": "document_type",
        "filters": [{"field": "document_type", "operator": "in", "value": ["Vertrag", "Angebot"]}],
    }
    count = _count(readings, _caller(services, issuer, ANNA), "paperless", selection)
    client = TestClient(create_app(services), base_url=PUBLIC)
    rows = _sample(client, issuer, count.provenance.evidence_id, ANNA, selection).json()["rows"]
    assert len(rows) == 20
    assert {row["document_type"] for row in rows} == {"Vertrag", "Angebot"}


def test_collection_sample_names_the_readable_collections(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    qdrant: ToolServer,
    catalog: Path,
) -> None:
    """A collection sample holds the collections the person may read, by name; no entry."""
    anna = _count(readings, _caller(services, issuer, ANNA), "qdrant", {})
    ben = _count(readings, _caller(services, issuer, BEN), "qdrant", {})
    client = TestClient(create_app(services), base_url=PUBLIC)
    qdrant.calls.clear()
    own = _sample(client, issuer, anna.provenance.evidence_id, ANNA, {})
    assert own.status_code == 200
    assert own.json()["rows"] == [{"collection": "wissen-alle"}, {"collection": "wissen-anna"}]
    assert [call["name"] for call in qdrant.calls] == ["list_collections"]
    bens = _sample(client, issuer, ben.provenance.evidence_id, BEN, {})
    assert bens.json()["rows"] == [{"collection": "wissen-alle"}]


def test_filters_in_another_order_are_the_same_selection(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    catalog: Path,
) -> None:
    """The evidence keeps the filters sorted; a sample with them reordered matches."""
    first = {"field": "document_type", "operator": "ne", "value": "Rechnung"}
    second = {"field": "document_type", "operator": "in", "value": ["Vertrag", "Angebot"]}
    third = {"field": "document_type", "operator": "ne", "value": "Angebot"}
    count = _count(
        readings,
        _caller(services, issuer, ANNA),
        "paperless",
        {"filters": [first, second, third]},
    )
    record = asyncio.run(services.evidence.get(str(count.provenance.evidence_id)))
    assert record is not None
    kept = [(item["operator"], item["values"]) for item in record.selection["filters"]]
    assert kept == sorted(kept)
    client = TestClient(create_app(services), base_url=PUBLIC)
    shown = _sample(
        client,
        issuer,
        count.provenance.evidence_id,
        ANNA,
        {"filters": [third, second, first]},
    )
    assert shown.status_code == 200
    assert {row["id"] for row in shown.json()["rows"]} >= {K_DOC}


def test_counting_reading_keeps_the_row_limit_an_administrator_set(
    *,
    services: Services,
    issuer: FakeIssuer,
    readings: Readings,
    catalog: Path,
) -> None:
    """d&a 1.7 with 1.8: a tightened limit of the source applies to the counting reading."""
    services.sources.protection.apply(
        "paperless", SourceSetting(limits=Limits(max_rows=100, timeout_s=30, concurrent=4))
    )
    with pytest.raises(SourceError) as refused:
        _count(readings, _caller(services, issuer, ANNA), "paperless", {})
    assert refused.value.reason == "result_incomplete"
    record = asyncio.run(services.evidence.get(str(refused.value.evidence_id)))
    assert record is not None
    assert record.complete is False
