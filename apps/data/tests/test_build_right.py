"""Build right in Studio checked before the handover (DAT-18-A6; d&a 1.10 step 5, oberflaeche 6.2).

Before "Dashboard in Studio bauen" Data checks the person's roles against the
roles of Studio's switcher surface in the platform catalog (`ui[]` id
`studio`, `visible_for_roles`). Without the build right the person stays in
Data with the message `DATA-BUILD-RIGHT` after pattern 8: part 1 "Sie dürfen
in Studio keine Dashboards bauen. Ihre Eingaben sind erhalten.", part 2 the
button "Baurecht anfragen", and below it "Ihre Auswertung finden Sie unter
„Meine Vorhaben“." (UXA-S04, RE-77). Studio's own refusal
`403 STUDIO-BUILD-001` is shown the same way (second safeguard). The button
sends one `POST /api/v1/build-requests` to Studio with the person's session
token exchanged for `papaia-studio`; the project stays as it was.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Iterator
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from definitions_double import MemoryStore
from fastapi.testclient import TestClient
from identity_double import HOLDER, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from model_double import ScriptModel, proposal, running
from papaia_kit.audit import validate_event
from source_double import ToolServer, serve, write_catalog
from sql_double import REGIONS, ErpDouble, Rights
from studio_double import (
    BUILD_REQUESTS_URL,
    HANDOVER_URL,
    FakeGateway,
    builder_entry,
    catalog,
    studio_entry,
)
from test_sql_source import sql_entry
from test_studio_query import ANNA, BEN, seed

from papaia_data.app import Services, create_app
from papaia_data.handover.studio import (
    Refused,
    Requested,
    Studio,
    build_requests_url,
    may_build,
)
from papaia_data.health import HealthMonitor
from papaia_data.suggest.gateway import ModelGateway

CORRELATION = "6a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
TOKEN = "exchanged-token-of-the-test"
NO_RIGHT = "Sie dürfen in Studio keine Dashboards bauen."
KEPT = "Ihre Eingaben sind erhalten."
REQUEST = "Baurecht anfragen"
FIND_IT = "Ihre Auswertung finden Sie unter „Meine Vorhaben“."
RECEIPT = (
    "Ihre Anfrage ist bei der Verwaltung. Sobald Sie Baurecht haben, "
    "übergeben Sie die Auswertung unter „Meine Vorhaben“ erneut."
)
BUILD = "Dashboard in Studio bauen"
STEP = re.compile(r"^/projects/(p-[0-9a-f]{16})/steps/([a-z]+)$")
_CSRF = re.compile(r'name="pk_csrf" value="([^"]+)"')
_FORM = re.compile(r'<form method="post" action="([^"]+)"')


# --- fixtures -------------------------------------------------------------------


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def store() -> MemoryStore:
    store = MemoryStore()
    seed(store)
    return store


@pytest.fixture
def model() -> Iterator[ScriptModel]:
    script = ScriptModel(rules=[('"frage": "[^"]*je Region', proposal("auftragswert", "region"))])
    with running(script) as served:
        yield served


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def studio_catalog() -> dict[str, Any]:
    """Studio's entry as the catalog currently names it; a test may replace it."""
    return {"entry": builder_entry()}


@pytest.fixture
def services(  # noqa: PLR0913, PLR0917 - pytest passes fixtures by position
    issuer: FakeIssuer,
    clock: FakeClock,
    rows: list[dict[str, Any]],
    tmp_path: Path,
    store: MemoryStore,
    model: ScriptModel,
    gateway: FakeGateway,
    studio_catalog: dict[str, Any],
) -> Services:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    studio = Studio(lambda: catalog(studio_catalog["entry"]), gateway)
    wired = wire(
        monitor,
        issuer,
        audit=rows.append,
        catalog_file=tmp_path / "services.json",
        store=store,
        studio=studio,
    )
    return dataclasses.replace(wired, model=ModelGateway(model.url, "key-for-tests", timeout=2.0))


@pytest.fixture
def app(services: Services, tmp_path: Path, issuer: FakeIssuer, clock: FakeClock) -> Iterator[Any]:
    erp = ErpDouble(rights={ANNA: Rights(frozenset(REGIONS)), BEN: Rights(frozenset(REGIONS))})
    server = ToolServer("mcp-mssql", services.sign_in.identity.keys, clock=clock, tools=erp.tools())
    for address in serve(server):
        write_catalog(tmp_path / "services.json", [sql_entry(address)])
        yield create_app(services)


def browser(app: Any, issuer: FakeIssuer, sub: str = ANNA, roles: list[str] | None = None) -> Any:
    """A browser signed in to Data's own interface as `sub` with `roles`."""
    client = TestClient(app, base_url=PUBLIC, follow_redirects=False)
    client.headers["X-Papaia-Correlation-Id"] = CORRELATION
    issuer.person_roles = ["data-member"] if roles is None else roles
    started = client.get("/auth/login", params={"next": "/"})
    finished = client.get(
        "/auth/callback", params=issuer.authorize(started.headers["location"], sub=sub)
    )
    assert finished.status_code == 303, finished.text
    return client


@pytest.fixture
def client(app: Any, issuer: FakeIssuer) -> Any:
    """Anna with a Data role and no Studio role: no build right."""
    return browser(app, issuer)


# --- helpers --------------------------------------------------------------------


def page(client: TestClient, path: str) -> str:
    shown = client.get(path, headers={"Accept": "text/html"})
    assert shown.status_code == 200, (path, shown.status_code, shown.text[:400])
    return unescape(shown.text)


def token_of(client: TestClient, path: str) -> str:
    found = _CSRF.search(client.get(path, headers={"Accept": "text/html"}).text)
    assert found is not None, path
    return found.group(1)


def submit(client: TestClient, path: str, target: str | None = None, **fields: str) -> Any:
    """Submit a form of the page at `path` (to `target`) with the page's CSRF token."""
    return client.post(
        target or path,
        data={"pk_csrf": token_of(client, path), **fields},
        headers={"Accept": "text/html"},
    )


def moved(answer: Any) -> tuple[str, str]:
    assert answer.status_code == 303, (answer.status_code, answer.text[:400])
    match = STEP.match(answer.headers["location"])
    assert match is not None, answer.headers["location"]
    return match.group(1), match.group(2)


def step(project: str, name: str) -> str:
    return f"/projects/{project}/steps/{name}"


def requested(project: str) -> str:
    return f"/projects/{project}/build-request"


def confirmed(client: TestClient) -> str:
    """A project walked by hand to the handover step; its id."""
    project, _ = moved(submit(client, "/ask"))
    submit(client, step(project, "dataset"), dataset="auftraege")
    submit(client, step(project, "metric"), metric="auftragswert", dimension="region")
    submit(client, step(project, "preview"), title="Auftragswert je Region")
    assert moved(submit(client, step(project, "confirm"))) == (project, "handover")
    return project


def kept(client: TestClient, project: str) -> dict[str, Any]:
    shown = client.get(f"/api/v1/projects/{project}").json()
    return {k: shown[k] for k in ("title", "step", "state", "selection", "analysis")}


def message(html: str) -> str:
    """The text of the pattern 8 box of the page, whitespace collapsed."""
    found = re.search(r'<div class="pk-error" role="alert">(.*?)</div>', html, re.S)
    assert found is not None, html[-2000:]
    return " ".join(re.sub(r"<[^>]+>", " ", found.group(1)).split())


def build_calls(gateway: FakeGateway) -> list[dict[str, Any]]:
    return [c for c in gateway.calls if c["url"] == BUILD_REQUESTS_URL]


# --- the pre-check in the catalog -------------------------------------------------


@pytest.mark.parametrize(
    ("entry", "roles", "expected"),
    [
        (builder_entry(), ["data-member"], False),
        (builder_entry(), ["data-member", "studio-author"], True),
        (builder_entry(roles=[]), ["data-member"], True),
        (builder_entry(roles=["studio-admin"]), ["studio-author"], False),
        # Without Studio's surface there is nothing to check against; Studio decides.
        (studio_entry(), ["data-member"], True),
    ],
    ids=["no-studio-role", "author", "every-person", "other-role", "no-surface"],
)
def test_the_build_right_follows_the_roles_of_studios_surface(
    entry: dict[str, Any], roles: list[str], expected: bool
) -> None:
    assert may_build(catalog(entry), frozenset(roles)) is expected


def test_without_a_catalog_the_build_right_is_left_to_studio() -> None:
    assert may_build(None, frozenset()) is True
    assert may_build(catalog(), frozenset()) is True


def test_the_build_request_address_is_a_declared_operation_of_studio() -> None:
    assert build_requests_url(catalog(builder_entry())) == BUILD_REQUESTS_URL
    assert build_requests_url(catalog(studio_entry())) is None
    assert build_requests_url(catalog(builder_entry(state="stopped"))) is None
    assert build_requests_url(None) is None


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ((202, b'{"state": "requested"}'), Requested("requested")),
        ((202, b'{"state": "not_needed"}'), Requested("not_needed")),
        ((202, b'{"state": "other"}'), Refused("unavailable", None)),
        ((200, b'{"state": "requested"}'), Refused("unavailable", None)),
        ((202, b"not json"), Refused("unavailable", None)),
        (
            (403, b'{"code": "forbidden_or_not_found"}'),
            Refused("right", None),
        ),
        ((401, b""), Refused("right", None)),
        ((503, b'{"code": "upstream_unavailable"}'), Refused("unavailable", None)),
        (OSError("connection refused"), Refused("unavailable", None)),
    ],
    ids=[
        "requested",
        "not-needed",
        "unknown-state",
        "wrong-status",
        "not-json",
        "forbidden",
        "unauthenticated",
        "unavailable",
        "unreachable",
    ],
)
def test_studios_answer_to_a_build_request_is_read_strictly(
    reply: tuple[int, bytes] | OSError, expected: Requested | Refused
) -> None:
    gateway = FakeGateway()
    gateway.build_reply = reply
    studio = Studio(lambda: catalog(builder_entry()), gateway)
    assert studio.request_build(BUILD_REQUESTS_URL, TOKEN, CORRELATION) == expected
    (call,) = gateway.calls
    assert call["body"] == {}
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert call["headers"]["X-Papaia-Correlation-Id"] == CORRELATION


# --- without build right: message, inputs kept, one request on click ---------------


def test_without_build_right_the_message_is_shown_and_the_inputs_are_kept(
    client: TestClient, gateway: FakeGateway
) -> None:
    project = confirmed(client)
    before = kept(client, project)
    shown = page(client, step(project, "handover"))

    assert message(shown).startswith(f"{NO_RIGHT} {KEPT} {REQUEST}")
    assert '<span data-pk-part="consequence">Ihre Eingaben sind erhalten.</span>' in shown
    assert 'data-pk-part="todo"' in shown and 'data-pk-part="id"' in shown
    assert FIND_IT in shown
    # The handover is not offered; the only action is the build request.
    assert BUILD not in shown
    assert _FORM.findall(shown)[-1] == requested(project)
    assert gateway.calls == []
    assert kept(client, project) == before
    assert before["state"] == "offen"
    assert before["step"] == "handover"


def test_one_click_sends_one_build_request_with_the_exchanged_token(
    client: TestClient,
    gateway: FakeGateway,
    rows: list[dict[str, Any]],
    issuer: FakeIssuer,
) -> None:
    project = confirmed(client)
    before = kept(client, project)
    del rows[:]

    answer = submit(client, step(project, "handover"), requested(project))
    assert answer.status_code == 200, answer.text[:400]
    shown = unescape(answer.text)
    assert RECEIPT in shown
    assert REQUEST not in shown.split(RECEIPT)[1]

    (call,) = gateway.calls
    assert call["url"] == BUILD_REQUESTS_URL
    assert call["body"] == {}
    assert call["headers"]["X-Papaia-Correlation-Id"] == CORRELATION
    sent = call["headers"]["Authorization"].removeprefix("Bearer ")
    assert issuer.claims(sent)["aud"] == "papaia-studio"
    assert issuer.claims(sent)["sub"] == ANNA
    assert kept(client, project) == before

    (row,) = rows
    assert row["operation"] == "request_build_right"
    assert (row["result"], row["error_code"]) == ("allowed", None)
    assert row["object_ref"] == {"type": "project", "id": project}
    assert row["correlation_id"] == CORRELATION
    validate_event({**row, "source_seq": 1})
    assert sent not in json.dumps(rows)


def test_a_handover_without_build_right_sends_nothing_and_shows_the_message(
    client: TestClient, gateway: FakeGateway, rows: list[dict[str, Any]]
) -> None:
    project = confirmed(client)
    before = kept(client, project)
    del rows[:]

    answer = submit(client, step(project, "handover"))
    assert answer.status_code == 403
    shown = unescape(answer.text)
    assert message(shown).startswith(f"{NO_RIGHT} {KEPT} {REQUEST}")
    assert FIND_IT in shown
    assert gateway.calls == []
    assert kept(client, project) == before
    (row,) = rows
    assert (row["operation"], row["result"]) == ("hand_over_analysis", "error")
    assert row["error_code"] == "DATA-BUILD-RIGHT"


def test_studios_refusal_of_the_build_right_shows_the_same_message(
    app: Any, issuer: FakeIssuer, gateway: FakeGateway
) -> None:
    # The catalog lets the author through; Studio refuses all the same.
    client = browser(app, issuer, roles=["data-member", "studio-author"])
    project = confirmed(client)
    assert BUILD in page(client, step(project, "handover"))
    gateway.refuse(403, "STUDIO-BUILD-001", "forbidden_or_not_found")

    answer = submit(client, step(project, "handover"))
    assert answer.status_code == 403
    shown = unescape(answer.text)
    assert message(shown).startswith(f"{NO_RIGHT} {KEPT} {REQUEST}")
    assert FIND_IT in shown
    assert "location" not in answer.headers
    (handover,) = gateway.calls
    assert handover["url"] == HANDOVER_URL
    assert kept(client, project)["state"] == "offen"

    receipt = submit(client, step(project, "handover"), requested(project))
    assert receipt.status_code == 200
    assert len(build_calls(gateway)) == 1


def test_with_build_right_the_handover_is_offered_without_the_message(
    app: Any, issuer: FakeIssuer
) -> None:
    client = browser(app, issuer, roles=["data-member", "studio-author"])
    project = confirmed(client)
    shown = page(client, step(project, "handover"))
    assert BUILD in shown
    assert NO_RIGHT not in shown
    assert REQUEST not in shown


def test_without_the_declared_build_request_part_2_names_the_way_to_the_right(
    client: TestClient, studio_catalog: dict[str, Any], gateway: FakeGateway
) -> None:
    project = confirmed(client)
    studio_catalog["entry"] = studio_entry(ui=builder_entry()["ui"])
    shown = page(client, step(project, "handover"))
    assert message(shown).startswith(f"{NO_RIGHT} {KEPT} Baurecht erhalten Sie über")
    assert REQUEST not in shown
    answer = submit(client, step(project, "handover"), requested(project))
    assert answer.status_code == 503
    assert gateway.calls == []


# --- the build request is refused safely ---------------------------------------------


def test_a_failed_build_request_is_named_and_the_project_stays(
    client: TestClient, gateway: FakeGateway, rows: list[dict[str, Any]]
) -> None:
    project = confirmed(client)
    before = kept(client, project)
    gateway.build_reply = (503, b'{"code": "upstream_unavailable"}')
    del rows[:]

    answer = submit(client, step(project, "handover"), requested(project))
    assert answer.status_code == 503
    shown = unescape(answer.text)
    assert RECEIPT not in shown
    assert REQUEST in shown
    assert kept(client, project) == before
    (row,) = rows
    assert (row["operation"], row["result"]) == ("request_build_right", "error")
    assert row["error_code"] == "PK-UPSTREAM-001"


def test_a_build_request_needs_the_csrf_token_and_no_other_field(
    client: TestClient, gateway: FakeGateway
) -> None:
    project = confirmed(client)
    target = requested(project)
    assert client.post(target, data={}, headers={"Accept": "text/html"}).status_code == 422
    wrong = client.post(target, data={"pk_csrf": "x"}, headers={"Accept": "text/html"})
    assert wrong.status_code == 422
    extra = submit(client, step(project, "handover"), target, sub=BEN)
    assert extra.status_code == 422
    assert gateway.calls == []


def test_a_build_request_for_someone_elses_project_is_not_found(
    app: Any, issuer: FakeIssuer, client: TestClient, gateway: FakeGateway
) -> None:
    project = confirmed(client)
    other = browser(app, issuer, BEN)
    token = token_of(other, "/ask")
    answer = other.post(
        requested(project), data={"pk_csrf": token}, headers={"Accept": "text/html"}
    )
    assert answer.status_code == 404
    assert gateway.calls == []


def test_a_build_request_before_the_handover_step_is_refused(
    client: TestClient, gateway: FakeGateway
) -> None:
    project, _ = moved(submit(client, "/ask"))
    answer = submit(client, "/ask", requested(project))
    assert answer.status_code == 422
    assert gateway.calls == []


def test_a_bearer_token_cannot_send_a_build_request(
    client: TestClient, issuer: FakeIssuer, gateway: FakeGateway
) -> None:
    project = confirmed(client)
    bearer = TestClient(client.app, base_url=PUBLIC, follow_redirects=False)
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, sub=ANNA, roles=["data-member"])
    answer = bearer.post(
        requested(project),
        content=b"",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    # A received token is never exchanged for Studio (RE-59).
    assert answer.status_code == 403
    assert gateway.calls == []
