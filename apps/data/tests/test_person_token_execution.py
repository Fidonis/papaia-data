"""Source calls with the exchanged token of the person, and the chain exchange.

d&a 1.5 (F-D05), security 1.5 no. 2-4, RE-03a, RE-96; DAT-06, DAT-09, PLT-47,
PLT-59. Every source call carries the person's identity: a chain from Studio
is exchanged by `papaia-data` (policy `data-chain`), a call of Data's own
interface by `papaia-data-ui` in one hop. The tool server double checks each
token with the kit's check chain, as a catalog source does.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from identity_double import (
    EXCHANGE,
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
from papaia_kit.audit import validate_event
from papaia_kit.authz import MISMATCH_EVENT
from source_double import ToolServer, entry, operation, serve, write_catalog
from starlette.requests import Request

from papaia_data.app import Services, create_app
from papaia_data.authz import RULES, Caller
from papaia_data.config import DEFAULT_CATALOG_FILE
from papaia_data.health import HealthMonitor
from papaia_data.identity import SESSION_COOKIE
from papaia_data.identity.exchange import MAX_TOKEN_AGE
from papaia_data.sources import SourceError
from papaia_data.sources.catalog import SourceCatalog

CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
ANNA = PERSON
BEN = "7d1e2f3a-4b5c-4d6e-8f70-81a2b3c4d5e6"
SEARCH = {"query": "invoices 2026"}
_LIST = next(rule for rule in RULES if rule.operation == "list_sources")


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
def paperless(services: Services, clock: FakeClock) -> ToolServer:
    return ToolServer("mcp-paperless", services.sign_in.identity.keys, clock=clock)


@pytest.fixture
def address(paperless: ToolServer) -> Iterator[str]:
    yield from serve(paperless)


@pytest.fixture
def catalog(catalog_file: Path, address: str) -> Path:
    write_catalog(
        catalog_file,
        [
            entry(
                "paperless",
                "mcp-paperless",
                address,
                [operation("search_documents"), operation("upload_document", "write")],
                description={"de": "Dokumentenarchiv", "en": "Document archive"},
            )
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


def _studio_caller(
    services: Services, issuer: FakeIssuer, *, sub: str = ANNA, origin: str | None = None
) -> Caller:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, sub=sub, roles=["data-member"])
    headers = {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}
    if origin is not None:
        headers["X-Papaia-Origin-Azp"] = origin
    return services.access.check(_request(headers), _LIST)


def _exchanges(issuer: FakeIssuer) -> list[dict[str, str]]:
    return [form for _, form in issuer.requests if form.get("grant_type") == EXCHANGE]


def _source_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Data's own rows of its source calls, each checked against papaia.audit/1.

    The kit's audit writer assigns `source_seq`; the row Data hands over must
    be a valid submission once it has one, as papaia-audit accepts it.
    """
    calls = [row for row in rows if row.get("role") == "caller"]
    for row in calls:
        assert "source_seq" not in row
        validate_event({**row, "source_seq": 1}, stage="submission")
    return calls


# --- chain exchange: Studio -> Data -> source ---------------------------------


def test_chain_exchange_as_anna_yields_origin_azp_at_target_from_policy(
    services: Services,
    issuer: FakeIssuer,
    paperless: ToolServer,
    catalog: Path,
    rows: list[dict[str, Any]],
) -> None:
    caller = _studio_caller(services, issuer)
    result = services.sources.call(caller, "paperless", "search_documents", SEARCH)
    assert result.structured == {"count": 2}
    assert result.content == ({"type": "text", "text": "2 documents"},)
    # The source saw Anna, Data's chain client as caller and one audience;
    # the origin comes from the policy (upstream_origins), not from a header.
    (seen,) = paperless.principals
    assert (seen.sub, seen.azp, seen.audience) == (ANNA, HOLDER, "mcp-paperless")
    assert (seen.origin_azp, seen.origin_source) == (STUDIO, "policy")
    assert seen.origin_asserted_by == STUDIO
    assert paperless.rows == []
    (form,) = _exchanges(issuer)
    assert form["client_id"] == HOLDER
    assert (form["audience"], form["scope"]) == ("mcp-paperless", "aud-mcp-paperless")
    assert paperless.calls == [{"name": "search_documents", "arguments": SEARCH}]
    assert paperless.headers[-1]["X-Papaia-Correlation-Id"] == CORRELATION
    assert paperless.deleted == 1
    (row,) = _source_rows(rows)
    assert (row["event"], row["role"], row["result"]) == ("operation", "caller", "allowed")
    # The caller row names what the source's server row names for the same
    # correlation id: the person, Data's chain client and the origin by policy.
    assert (row["sub"], row["azp"], row["aud"]) == (ANNA, HOLDER, "mcp-paperless")
    assert (row["origin_azp"], row["origin_source"]) == (STUDIO, "policy")
    assert (row["sub"], row["azp"]) == (seen.sub, seen.azp)
    assert (row["origin_azp"], row["origin_source"]) == (seen.origin_azp, seen.origin_source)
    assert (row["catalog_id"], row["operation"], row["effect"]) == (
        "paperless",
        "search_documents",
        "read",
    )
    assert (row["identity_kind"], row["service_account"]) == ("person", None)
    assert row["error_code"] is None
    assert row["correlation_id"] == CORRELATION


def test_forged_origin_header_is_recorded_and_changes_nothing(
    services: Services,
    issuer: FakeIssuer,
    paperless: ToolServer,
    catalog: Path,
    rows: list[dict[str, Any]],
) -> None:
    caller = _studio_caller(services, issuer, origin="assist-gate")
    (mismatch,) = [row for row in rows if row["event"] == MISMATCH_EVENT]
    assert (mismatch["result"], mismatch["origin_azp"]) == ("allowed", STUDIO)
    assert mismatch["origin_asserted_by"] == "assist-gate"
    services.sources.call(caller, "paperless", "search_documents", SEARCH)
    (seen,) = paperless.principals
    # Data passes on the origin it derived from azp, never the forged header.
    assert paperless.headers[-1]["X-Papaia-Origin-Azp"] == STUDIO
    assert (seen.origin_azp, seen.origin_source) == (STUDIO, "policy")


def test_chain_tokens_are_used_at_most_sixty_seconds(
    services: Services, issuer: FakeIssuer, clock: FakeClock, catalog: Path
) -> None:
    caller = _studio_caller(services, issuer)
    services.sources.call(caller, "paperless", "search_documents", SEARCH)
    clock.now += MAX_TOKEN_AGE - 1
    services.sources.call(caller, "paperless", "search_documents", SEARCH)
    assert len(_exchanges(issuer)) == 1
    clock.now += 2
    services.sources.call(caller, "paperless", "search_documents", SEARCH)
    assert len(_exchanges(issuer)) == 2


def test_chain_holder_never_exchanges_beyond_its_declared_downstream(
    services: Services, issuer: FakeIssuer, catalog_file: Path, address: str
) -> None:
    # A catalog entry of Studio's audience is not a chain target (data-handover
    # belongs to papaia-data-ui alone).
    write_catalog(catalog_file, [entry("studio", "papaia-studio", address, [operation("find")])])
    caller = _studio_caller(services, issuer)
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "studio", "find", SEARCH)
    assert (refused.value.error_class, refused.value.reason) == (
        "forbidden_or_not_found",
        "chain_not_declared",
    )
    assert _exchanges(issuer) == []


# --- Data's own interface: one hop -----------------------------------------------


def test_interface_session_is_exchanged_in_one_hop_with_origin_from_azp(
    services: Services,
    issuer: FakeIssuer,
    paperless: ToolServer,
    catalog: Path,
    rows: list[dict[str, Any]],
) -> None:
    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    started = client.get("/auth/login")
    client.get("/auth/callback", params=issuer.authorize(started.headers["location"]))
    cookie = client.cookies[SESSION_COOKIE]
    caller = services.access.check(_request({"Cookie": f"{SESSION_COOKIE}={cookie}"}), _LIST)
    services.sources.call(caller, "paperless", "search_documents", SEARCH)
    (seen,) = paperless.principals
    assert (seen.sub, seen.azp) == (ANNA, UI)
    assert (seen.origin_azp, seen.origin_source) == (UI, "azp")
    assert "X-Papaia-Origin-Azp" not in paperless.headers[-1]
    (form,) = _exchanges(issuer)
    assert form["client_id"] == UI
    (row,) = _source_rows(rows)
    assert (row["sub"], row["azp"], row["origin_azp"]) == (ANNA, UI, UI)
    assert (row["origin_source"], row["result"]) == ("azp", "allowed")


# --- the person and the rights of the source ------------------------------------


def test_without_a_person_no_source_is_called(
    services: Services,
    issuer: FakeIssuer,
    paperless: ToolServer,
    catalog: Path,
    rows: list[dict[str, Any]],
) -> None:
    caller = Caller(
        sub="service-account-1",
        roles=frozenset({"data-member"}),
        azp=SERVICE_ACCOUNT,
        expires_at=int(issuer.clock()) + 60,
        correlation_id=CORRELATION,
        person=False,
        token=issuer.person_token(azp=SERVICE_ACCOUNT, aud=HOLDER, sid=None),
    )
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "paperless", "search_documents", SEARCH)
    assert (refused.value.reason, refused.value.status) == ("no_person", 403)
    assert _exchanges(issuer) == []
    assert paperless.principals == []
    (row,) = _source_rows(rows)
    assert (row["result"], row["error_code"]) == ("denied", "PK-ACCESS-001")
    assert (row["identity_kind"], row["service_account"]) == ("service", SERVICE_ACCOUNT)
    assert (row["origin_azp"], row["origin_source"]) == (None, None)


@pytest.mark.parametrize("deny_with", ["tool", "http"])
@pytest.mark.usefixtures("catalog")
def test_ben_without_rights_in_the_source_gets_no_access_and_no_server_error(
    services: Services,
    issuer: FakeIssuer,
    paperless: ToolServer,
    rows: list[dict[str, Any]],
    deny_with: str,
) -> None:
    paperless.deny, paperless.deny_with = {BEN}, deny_with
    anna = services.sources.call(
        _studio_caller(services, issuer), "paperless", "search_documents", SEARCH
    )
    assert anna.structured == {"count": 2}
    with pytest.raises(SourceError) as refused:
        services.sources.call(
            _studio_caller(services, issuer, sub=BEN), "paperless", "search_documents", SEARCH
        )
    assert refused.value.error_class == "forbidden_or_not_found"
    assert refused.value.status == 403
    # Anna's exchanged token is never handed to Ben.
    assert [p.sub for p in paperless.principals][-1] == BEN
    assert len(_exchanges(issuer)) == 2
    assert [row["result"] for row in _source_rows(rows)] == ["allowed", "denied"]


def test_after_the_age_limit_the_identity_service_is_asked_again(
    services: Services, issuer: FakeIssuer, clock: FakeClock, catalog: Path
) -> None:
    caller = _studio_caller(services, issuer)
    services.sources.call(caller, "paperless", "search_documents", SEARCH)
    clock.now += MAX_TOKEN_AGE + 1
    issuer.reachable = False
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "paperless", "search_documents", SEARCH)
    assert refused.value.error_class == "upstream_unavailable"


# --- only through the contract ---------------------------------------------------


def test_removed_entry_is_source_unavailable_without_an_exchange(
    services: Services, issuer: FakeIssuer, catalog: Path, catalog_file: Path
) -> None:
    caller = _studio_caller(services, issuer)
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "sql", "run_query", SEARCH)
    assert (refused.value.error_class, refused.value.reason) == (
        "upstream_unavailable",
        "source_removed",
    )
    assert refused.value.code == "PK-UPSTREAM-001"
    assert _exchanges(issuer) == []


def test_changed_capability_is_reported_as_source_changed(
    services: Services, issuer: FakeIssuer, catalog: Path
) -> None:
    caller = _studio_caller(services, issuer)
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "paperless", "count_documents", SEARCH)
    assert (refused.value.error_class, refused.value.reason) == (
        "contract_mismatch",
        "source_changed",
    )
    assert _exchanges(issuer) == []


def test_only_reading_operations_are_called(
    services: Services, issuer: FakeIssuer, catalog: Path
) -> None:
    caller = _studio_caller(services, issuer)
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "paperless", "upload_document", {"id": "1"})
    assert refused.value.reason == "not_a_read_operation"
    assert _exchanges(issuer) == []


@pytest.mark.parametrize(
    "arguments",
    [{"query": "x", "extra": 1}, {"query": 7}, {}, {"query": "x" * 201}, ["query"]],
    ids=["unknown-field", "wrong-type", "missing", "too-long", "not-an-object"],
)
def test_arguments_are_checked_against_the_declared_schema(
    services: Services, issuer: FakeIssuer, catalog: Path, arguments: Any
) -> None:
    caller = _studio_caller(services, issuer)
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "paperless", "search_documents", arguments)
    assert refused.value.error_class == "invalid_input"
    assert _exchanges(issuer) == []


@pytest.mark.parametrize(
    ("entry_id", "name"),
    [
        ("Paperless", "search_documents"),
        ("paperless", "search documents"),
        ("paper..less", "search_documents"),
        ("paperless.", "search_documents"),
    ],
)
def test_malformed_names_are_refused(
    services: Services, issuer: FakeIssuer, catalog: Path, entry_id: str, name: str
) -> None:
    with pytest.raises(SourceError) as refused:
        services.sources.call(_studio_caller(services, issuer), entry_id, name, SEARCH)
    assert refused.value.error_class == "invalid_input"


def test_unreachable_source_is_unavailable(
    services: Services, issuer: FakeIssuer, catalog_file: Path
) -> None:
    write_catalog(
        catalog_file,
        [entry("paperless", "mcp-paperless", "http://127.0.0.1:9/mcp", [operation("search")])],
    )
    with pytest.raises(SourceError) as refused:
        services.sources.call(_studio_caller(services, issuer), "paperless", "search", SEARCH)
    assert (refused.value.error_class, refused.value.status) == ("upstream_unavailable", 503)


def test_plain_json_answers_are_read_as_well(
    services: Services, issuer: FakeIssuer, paperless: ToolServer, catalog: Path
) -> None:
    paperless.sse = False
    caller = _studio_caller(services, issuer)
    result = services.sources.call(caller, "paperless", "search_documents", SEARCH)
    assert result.structured == {"count": 2}


def test_tokens_never_reach_the_log_or_the_audit(
    services: Services,
    issuer: FakeIssuer,
    catalog: Path,
    rows: list[dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    caller = _studio_caller(services, issuer)
    services.sources.call(caller, "paperless", "search_documents", SEARCH)
    assert caller.token is not None
    assert caller.token not in caplog.text
    assert caller.token not in json.dumps(rows)
    assert caller.token not in repr(caller)
    assert "invoices" not in json.dumps(rows)


# --- GET /api/v1/sources ----------------------------------------------------------


def test_sources_are_listed_from_the_catalog_with_their_reading_operations(
    services: Services, issuer: FakeIssuer, catalog: Path, catalog_file: Path, address: str
) -> None:
    client = TestClient(create_app(services), base_url=PUBLIC)
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-member"])
    response = client.get("/api/v1/sources", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["format"] == "papaia-data.sources/1"
    (source,) = body["sources"]
    assert source["id"] == "paperless"
    assert source["audience"] == "mcp-paperless"
    assert [op["name"] for op in source["operations"]] == ["search_documents"]
    assert source["description"]["en"] == "Document archive"
    # Data names catalog ids only, never the address of a source.
    assert address not in response.text
    # A further catalog entry appears without any change to Data (DAT-09-A2).
    write_catalog(
        catalog_file,
        [
            entry("paperless", "mcp-paperless", address, [operation("search_documents")]),
            entry("probe", "mcp-probe", address, [operation("probe_read")]),
            entry("writer", "mcp-writer", address, [operation("put", "write")]),
        ],
    )
    services.sources.catalog.refresh()
    listed = client.get("/api/v1/sources", headers={"Authorization": f"Bearer {token}"}).json()
    assert [s["id"] for s in listed["sources"]] == ["paperless", "probe"]


def test_without_a_catalog_no_source_is_listed(services: Services, issuer: FakeIssuer) -> None:
    client = TestClient(create_app(services), base_url=PUBLIC)
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-member"])
    body = client.get("/api/v1/sources", headers={"Authorization": f"Bearer {token}"}).json()
    assert body["sources"] == []


def test_the_service_builds_with_the_default_catalog_path(
    issuer: FakeIssuer, clock: FakeClock
) -> None:
    async def up() -> bool:
        return True

    wire(HealthMonitor(database=up, identity=up, clock=clock), issuer)
    # Nothing is mounted at the default path outside the add-on's container.
    assert SourceCatalog(Path(DEFAULT_CATALOG_FILE)).sources() == []


def test_a_caller_without_a_token_of_the_person_reaches_no_source(
    services: Services, issuer: FakeIssuer, catalog: Path
) -> None:
    caller = Caller(
        sub=ANNA,
        roles=frozenset({"data-member"}),
        azp=STUDIO,
        expires_at=int(issuer.clock()) + 60,
        correlation_id=CORRELATION,
    )
    with pytest.raises(SourceError) as refused:
        services.sources.call(caller, "paperless", "search_documents", SEARCH)
    assert refused.value.reason == "no_person"
    assert _exchanges(issuer) == []


def test_a_schema_that_does_not_resolve_is_a_changed_source(
    services: Services, issuer: FakeIssuer, catalog_file: Path, address: str
) -> None:
    broken = operation("search", input_schema={"$ref": "#/$defs/missing"})
    write_catalog(catalog_file, [entry("paperless", "mcp-paperless", address, [broken])])
    with pytest.raises(SourceError) as refused:
        services.sources.call(_studio_caller(services, issuer), "paperless", "search", SEARCH)
    assert refused.value.reason == "source_schema"
    assert _exchanges(issuer) == []


@pytest.mark.parametrize(
    ("entry_id", "name", "arguments", "result", "code"),
    [
        ("sql", "run_query", SEARCH, "error", "PK-UPSTREAM-001"),
        ("paperless", "count_documents", SEARCH, "error", "PK-CONTRACT-001"),
        ("paperless", "upload_document", {"id": "1"}, "denied", "PK-ACCESS-001"),
        ("paperless", "search_documents", {"query": 7}, "error", "PK-INPUT-001"),
    ],
    ids=["removed", "changed", "not-reading", "invalid-arguments"],
)
def test_every_refused_call_leaves_a_valid_caller_row(
    services: Services,
    issuer: FakeIssuer,
    *,
    catalog: Path,
    rows: list[dict[str, Any]],
    entry_id: str,
    name: str,
    arguments: Any,
    result: str,
    code: str,
) -> None:
    with pytest.raises(SourceError):
        services.sources.call(_studio_caller(services, issuer), entry_id, name, arguments)
    (row,) = _source_rows(rows)
    assert (row["result"], row["error_code"]) == (result, code)
    assert (row["catalog_id"], row["operation"]) == (entry_id, name)
    assert "reason" not in row
    assert "tool" not in row


@pytest.mark.parametrize("tool", ["Search_Documents", "search-documents", "search..documents"])
def test_tools_whose_names_cannot_be_audited_are_neither_listed_nor_called(
    services: Services, issuer: FakeIssuer, catalog_file: Path, address: str, tool: str
) -> None:
    # The catalog admits these names; papaia.audit/1 does not take them as an
    # operation, and a call that cannot be recorded is not made.
    write_catalog(catalog_file, [entry("paperless", "mcp-paperless", address, [operation(tool)])])
    assert services.sources.catalog.sources() == []
    with pytest.raises(SourceError) as refused:
        services.sources.call(_studio_caller(services, issuer), "paperless", tool, SEARCH)
    assert refused.value.reason == "malformed_name"
    assert _exchanges(issuer) == []


@pytest.fixture
def listener() -> Iterator[tuple[str, list[str]]]:
    """A local HTTP listener that counts every request it gets."""
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return None

        def do_GET(self) -> None:  # noqa: N802 - http.server naming
            seen.append(self.path)
            body = json.dumps({"type": "integer"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/schema+json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", seen
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.parametrize(
    "reference",
    ["{base}/x.json", "{base}/x.json#/$defs/y", "relative.json"],
    ids=["remote", "remote-fragment", "relative"],
)
def test_a_schema_that_points_outside_itself_is_never_fetched(
    services: Services,
    issuer: FakeIssuer,
    *,
    catalog_file: Path,
    address: str,
    listener: tuple[str, list[str]],
    rows: list[dict[str, Any]],
    reference: str,
) -> None:
    base, seen = listener
    schema = {"type": "object", "properties": {"query": {"$ref": reference.format(base=base)}}}
    remote = operation("search", input_schema=schema)
    write_catalog(catalog_file, [entry("paperless", "mcp-paperless", address, [remote])])
    with pytest.raises(SourceError) as refused:
        services.sources.call(_studio_caller(services, issuer), "paperless", "search", SEARCH)
    assert (refused.value.error_class, refused.value.reason) == (
        "contract_mismatch",
        "source_schema",
    )
    assert seen == []
    assert _exchanges(issuer) == []
    (row,) = _source_rows(rows)
    assert row["result"] == "error"
