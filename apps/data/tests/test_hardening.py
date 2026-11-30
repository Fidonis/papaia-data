"""Hardening of the service (DAT-27; d&a 1.1, sich 3.5).

- A3: every route of the application, called with invalid types, lengths and
  characters in its path, query, form and body, answers without a 5xx; an
  invalid body or query of a route that takes one answers 422 in the
  `error.v1` envelope, without echoing the input (the module API for the
  personal area answers as its contract says: 400 for a body of the wrong
  shape, 422 for invalid field values).
- A5: a bearer token living longer than 300 s, or without the audience
  `papaia-data`, answers 401 and leaves one `denied` row; the sign-in takes no
  access token living longer either.
- A6: every answer carries a content policy without `unsafe-eval` and without
  foreign sources, and the other protective headers.
- Input limits: an oversized body or address is refused before any route runs.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from archive_double import ArchiveDouble, archive_operations
from definitions_double import DATASET
from fastapi.testclient import TestClient
from identity_double import (
    DATASET_SOURCES,
    HOLDER,
    ISSUER,
    ME,
    PERSON,
    PUBLIC,
    STUDIO,
    FakeClock,
    FakeIssuer,
    wire,
)
from me_double import MemoryMeStore
from source_double import ToolServer, entry, serve, write_catalog
from test_authz import (
    ARCHIVE_ANALYSIS,
    ARCHIVE_OPERATIONS,
    EXAMPLES,
    PATH_VALUES,
    STUDIO_ONLY,
    _evidence,
    _seeded,
)

from papaia_data import authz
from papaia_data.app import Services, create_app
from papaia_data.health import HealthMonitor
from papaia_data.identity import SESSION_COOKIE
from papaia_data.tasks.store import NewRequest
from papaia_data.ui import csrf_token

ROLES = ["data-member", "data-author", "data-reviewer", "data-admin"]
CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
LONG = "x" * 70_000
# Invalid values for a field of a JSON body, by what they break.
BAD_VALUES: dict[str, Any] = {
    "null": None,
    "number": 12345,
    "bool": True,
    "list": [],
    "object": {},
    "long": LONG,
    "controls": "a\u0000b\u202e",
}
# Invalid values for one segment of an address.
BAD_SEGMENTS = (
    "x" * 300,
    "%00",
    "..%2F..",
    "%E2%80%AE",
    "-1",
    "99999999999999999999999",
    "%F0%9F%92%A9",
    "a%20b",
    "%27%20OR%201%3D1--",
)
# Raw bodies that are no JSON object.
BAD_BODIES = (b"not json", b"[]", b"null", b"1", b'"x"', b"{", "ä".encode("latin-1"))
ME_BASE = "/api/v1/me"
ME_EXAMPLES: dict[str, dict[str, Any]] = {
    "me_replace_settings": {"json": {"start_page": "catalog"}},
    "me_erase_projects": {"json": {}},
}
ME_PATHS = {"{group}": "console"}


def _type_of(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    if value is None:
        return "null"
    return {str: "string", list: "list", dict: "object"}[type(value)]


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def services(
    issuer: FakeIssuer, clock: FakeClock, rows: list[dict[str, Any]], tmp_path: Path
) -> Services:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    services = wire(
        monitor,
        issuer,
        audit=rows.append,
        store=_seeded(),
        catalog_file=tmp_path / "services.json",
        evidence=_evidence(),
    )
    # The objects of the path values of `test_authz`: PERSON's project and
    # Olga's open metric request that PERSON receives.
    assert isinstance(services.me, MemoryMeStore)
    services.me.add_project(PERSON, "vorhaben-1", "Frage")
    services.me.add_project("olga", "vorhaben-2", "Frage")
    new = NewRequest("vorhaben-2", "olga", None, "auftraege")
    asyncio.run(services.tasks.open_request("req-00000000000000a1", new))
    return services


@pytest.fixture
def client(services: Services, clock: FakeClock, tmp_path: Path) -> Iterator[TestClient]:
    archive = ToolServer(
        "mcp-paperless", services.sign_in.identity.keys, clock=clock, answer=ArchiveDouble().answer
    )
    served = serve(archive)
    address = next(served)
    # The archive double next to the sources the dataset templates read, with
    # their declared class (DAT-24): a dataset body passes the class check.
    dataset_sources = json.loads(DATASET_SOURCES.read_text(encoding="utf-8"))["services"]
    write_catalog(
        tmp_path / "services.json",
        [entry("paperless", "mcp-paperless", address, archive_operations()), *dataset_sources],
    )
    yield TestClient(
        create_app(services), base_url=PUBLIC, follow_redirects=False, raise_server_exceptions=False
    )
    next(served, None)


def _sign_in(client: TestClient, issuer: FakeIssuer) -> None:
    issuer.person_roles = ROLES
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    assert client.get("/auth/callback", params=answer).status_code == 303


def _bearer(issuer: FakeIssuer, azp: str = STUDIO, **changes: Any) -> dict[str, str]:
    options: dict[str, Any] = {"azp": azp, "aud": HOLDER, "roles": ROLES, **changes}
    return {
        "Authorization": f"Bearer {issuer.person_token(**options)}",
        "X-Papaia-Correlation-Id": CORRELATION,
    }


# --- A3: fuzzing over every route -------------------------------------------


def _routes() -> list[dict[str, Any]]:
    matrix = authz.role_matrix()
    found = [{**rule, "kind": "api"} for rule in matrix["routes"]]
    found += [{**rule, "kind": "me"} for rule in matrix["me_routes"]]
    found += [{**rule, "kind": "me"} for rule in matrix["task_routes"]]
    found += [{**rule, "kind": "public"} for rule in matrix["public"]]
    return found


def _path(rule: dict[str, Any]) -> str:
    path: str = rule["path"]
    if rule.get("operation") in ARCHIVE_OPERATIONS:
        path = path.replace("{analysis_id}", ARCHIVE_ANALYSIS)
    for name, value in {**PATH_VALUES, **ME_PATHS}.items():
        path = path.replace(name, value)
    return path.replace("{version}", "1").replace("{folder}", "css").replace("{name}", "a.css")


def _example(rule: dict[str, Any]) -> dict[str, Any]:
    operation = rule.get("operation", "")
    return {k: dict(v) for k, v in {**EXAMPLES, **ME_EXAMPLES}.get(operation, {}).items()}


def _headers(rule: dict[str, Any], client: TestClient, issuer: FakeIssuer) -> dict[str, str]:
    """Who calls: Studio's or My area's token, or the session of Data's interface."""
    if rule["kind"] == "me":
        headers = _bearer(issuer, azp=ME)
        if rule["method"] != "GET":
            headers.update({"If-Match": '"console-0"', "Idempotency-Key": "fuzz-key-0001"})
        return headers
    if rule.get("operation") in STUDIO_ONLY or rule["kind"] == "public":
        return _bearer(issuer)
    _sign_in(client, issuer)
    return {"X-Papaia-Correlation-Id": CORRELATION}


def _no_5xx(response: Any, what: str) -> None:
    assert response.status_code < 500, (what, response.status_code, response.text[:300])


def _invalid(response: Any, what: str, me: bool) -> None:
    """422 without the input in the answer; the personal-area contract answers a body
    that is no JSON or not its shape with `400 malformed_request`, field values with 422."""
    allowed = (400, 422) if me else (422,)
    assert response.status_code in allowed, (what, response.status_code, response.text[:300])
    assert LONG[:200] not in response.text, what
    assert "\u202e" not in response.text, what


def _with_csrf(client: TestClient, example: dict[str, Any], headers: dict[str, str]) -> None:
    key = client.cookies.get(SESSION_COOKIE)
    if "data" in example and key and "Authorization" not in headers:
        example["data"]["pk_csrf"] = csrf_token(key)


def _bad_values(part: str, value: Any) -> Iterator[tuple[str, Any]]:
    """Values that break a field of `part`: another JSON type, or a text too long
    or with control characters. A form or query value is text, its long value
    stays within the address limit so that the field's own check refuses it."""
    for name, bad in BAD_VALUES.items():
        if part == "json":
            if name in ("long", "controls") or _type_of(bad) != _type_of(value):
                yield name, bad
        elif isinstance(bad, str):
            yield name, LONG[:5000] if name == "long" else bad


def _mutations(example: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Request variants with exactly one invalid part each."""
    for part in ("json", "data", "params"):
        if part not in example:
            continue
        valid = example[part]
        yield f"{part}: unknown field", {**example, part: {**valid, "zz_unknown": "1"}}
        for field, value in valid.items():
            if field == "pk_csrf":
                continue
            for name, bad in _bad_values(part, value):
                yield f"{part}.{field}: {name}", {**example, part: {**valid, field: bad}}
    if "json" in example:
        for raw in BAD_BODIES:
            variant = {k: v for k, v in example.items() if k != "json"}
            variant["content"] = raw
            yield f"body {raw[:12]!r}", variant


@pytest.mark.parametrize("rule", _routes(), ids=lambda r: f"{r['method']} {r['path']}")
def test_invalid_inputs_never_answer_5xx_and_invalid_bodies_answer_422(
    rule: dict[str, Any], client: TestClient, issuer: FakeIssuer
) -> None:
    headers = _headers(rule, client, issuer)
    path, method = _path(rule), rule["method"]
    for name in re.findall(r"\{[a-z_]+\}", rule["path"]):
        for bad in BAD_SEGMENTS:
            fuzzed = _path({**rule, "path": rule["path"].replace(name, bad)})
            response = client.request(method, fuzzed, headers=headers, **_example(rule))
            _no_5xx(response, f"{name}={bad[:20]}")
    response = client.request(method, path, headers=headers, params={"zz": LONG[:4000]})
    _no_5xx(response, "long unknown query parameter")
    for what, variant in _mutations(_example(rule)):
        _with_csrf(client, variant, headers)
        extra = {"Content-Type": "application/json"} if "content" in variant else {}
        response = client.request(method, path, headers={**headers, **extra}, **variant)
        _invalid(response, what, rule["kind"] == "me")


def test_a_validation_error_answers_in_the_envelope_without_the_input(
    client: TestClient, issuer: FakeIssuer
) -> None:
    response = client.get(
        f"/api/v1/analyses/{ARCHIVE_ANALYSIS}/archive",
        params={"version": "abc\u202e"},
        headers=_bearer(issuer),
    )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "PK-INPUT-001"
    assert "abc" not in response.text


# --- input limits --------------------------------------------------------------


# Without a token: the limit answers before the rights check would (401), and
# no route and no check runs, so no audit row is written.


def _refused_early(response: Any, rows: list[dict[str, Any]]) -> None:
    assert response.status_code == 422, response.text[:200]
    assert response.json()["code"] == "PK-INPUT-001"
    assert rows == []


def test_an_oversized_body_is_refused_before_the_route(
    client: TestClient, rows: list[dict[str, Any]]
) -> None:
    body = json.dumps({"id": "neu", "title": "x" * (2 * 1024 * 1024)})
    response = client.post(
        "/api/v1/datasets", content=body, headers={"Content-Type": "application/json"}
    )
    _refused_early(response, rows)


def test_an_oversized_body_without_length_is_refused(
    client: TestClient, rows: list[dict[str, Any]]
) -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(64):
            yield b"x" * 65_536

    response = client.post(
        "/api/v1/datasets", content=chunks(), headers={"Content-Type": "application/json"}
    )
    _refused_early(response, rows)


def test_a_malformed_length_is_refused(client: TestClient, rows: list[dict[str, Any]]) -> None:
    response = client.post(
        "/api/v1/datasets",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": "2x"},
    )
    assert response.status_code in (400, 422)
    assert rows == []


def test_an_oversized_address_is_refused(client: TestClient, rows: list[dict[str, Any]]) -> None:
    _refused_early(client.get("/api/v1/datasets", params={"q": "x" * 9000}), rows)


def test_a_body_within_the_limit_reaches_the_route(client: TestClient, issuer: FakeIssuer) -> None:
    body = json.dumps({"id": "neu", **DATASET}) + " " * (128 * 1024)
    response = client.post(
        "/api/v1/datasets",
        content=body,
        headers={**_bearer(issuer), "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.text[:200]


# --- A5: token lifetime and audience ---------------------------------------------


@pytest.mark.parametrize("lifetime", [301, 3600])
def test_a_token_living_longer_than_300_seconds_answers_401(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]], lifetime: int
) -> None:
    response = client.get("/api/v1/datasets", headers=_bearer(issuer, lifetime=lifetime))
    assert response.status_code == 401
    assert response.json()["code"] == "PK-AUTH-001"
    (row,) = rows
    assert (row["result"], row["operation"], row["error_code"]) == (
        "denied",
        "list_datasets",
        "PK-AUTH-001",
    )
    assert "token" not in json.dumps(row).lower().replace("token_", "")


def test_a_token_of_300_seconds_is_accepted(client: TestClient, issuer: FakeIssuer) -> None:
    assert client.get("/api/v1/datasets", headers=_bearer(issuer, lifetime=300)).status_code == 200


@pytest.mark.parametrize("aud", [None, "papaia-studio", ["papaia-studio"]])
def test_a_token_without_the_audience_of_data_answers_401(
    client: TestClient, issuer: FakeIssuer, aud: Any
) -> None:
    options: dict[str, Any] = {"azp": STUDIO, "roles": ROLES, "aud": aud}
    token = issuer.person_token(**options)
    response = client.get("/api/v1/datasets", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_the_sign_in_takes_no_access_token_living_longer_than_300_seconds(
    client: TestClient, issuer: FakeIssuer
) -> None:
    issuer.person_roles = ROLES
    issuer.access_lifetime = 3600
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    finished = client.get("/auth/callback", params=answer)
    assert SESSION_COOKIE not in finished.cookies
    assert client.get("/api/v1/datasets").status_code == 401


# --- A6: protective headers on every answer --------------------------------------


def _policy_problems(policy: str) -> list[str]:
    """`unsafe-eval`, framing, and every source beyond the own origin and the sign-in."""
    problems = ["unsafe-eval"] if "unsafe-eval" in policy else []
    sign_in = "{0.scheme}://{0.netloc}".format(urlsplit(ISSUER))
    sources = re.findall(r"(?:[a-z][a-z0-9+.-]*:|\*)[^\s;]*", policy)
    problems += [f"foreign source {s}" for s in sources if s != sign_in]
    if "frame-ancestors 'none'" not in policy:
        problems.append("framing allowed")
    return problems


def _answers(client: TestClient, issuer: FakeIssuer) -> Iterator[tuple[str, Any]]:
    yield "health", client.get("/healthz")
    yield "unknown api", client.get("/api/v1/nothing", headers=_bearer(issuer))
    yield "api without token", client.get("/api/v1/datasets")
    yield "api", client.get("/api/v1/datasets", headers=_bearer(issuer))
    yield "kit asset", client.get("/_kit/0/css/a.css")
    yield "login", client.get("/auth/login", params={"next": "/"})
    _sign_in(client, issuer)
    yield "page", client.get("/", headers={"Accept": "text/html"})
    yield "page not found", client.get("/nothing", headers={"Accept": "text/html"})


def test_every_answer_carries_a_strict_content_policy_and_protective_headers(
    client: TestClient, issuer: FakeIssuer
) -> None:
    for what, response in _answers(client, issuer):
        policy = response.headers.get("content-security-policy", "")
        assert policy, what
        assert _policy_problems(policy) == [], (what, policy)
        assert response.headers.get("x-content-type-options") == "nosniff", what
        assert response.headers.get("x-frame-options") == "DENY", what
        assert response.headers.get("referrer-policy") in ("no-referrer", "same-origin"), what
        assert response.headers.get("cross-origin-opener-policy") == "same-origin", what
        assert response.headers.get("cross-origin-resource-policy") == "same-origin", what
        assert "max-age=" in response.headers.get("strict-transport-security", ""), what
        assert "camera=()" in response.headers.get("permissions-policy", ""), what


def test_a_page_keeps_its_own_policy(client: TestClient, issuer: FakeIssuer) -> None:
    _sign_in(client, issuer)
    policy = client.get("/", headers={"Accept": "text/html"}).headers["content-security-policy"]
    assert "script-src 'self'" in policy
    assert "unsafe-inline" not in policy
