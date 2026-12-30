"""The guided dialog from a question to the handover (DAT-01; d&a 1.10, oberflaeche 6.2).

A person walks `question` -> `dataset` -> `metric` (with dimension) ->
`preview` (with title) -> `confirm` -> `handover` in Data's own interface,
with forms only: no script, no SQL, no text field except the optional
question and the title. The project ("Vorhaben") keeps the reached step and
the selection; it is the person's own and invisible to anyone else.

Every case runs in process against the doubles of the identity service, the
SQL tool server (`sql_double`), the model gateway (`model_double`) and
Studio's gateway (`studio_double`): the module part of walk W1.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterator
from decimal import Decimal
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from a11y_baseline import problems
from definitions_double import MemoryStore
from fastapi.testclient import TestClient
from identity_double import PERSON, PUBLIC, FakeClock, FakeIssuer, wire
from model_double import ScriptModel, proposal, running
from source_double import ToolServer, serve, write_catalog
from sql_double import REGIONS, ErpDouble, Rights
from studio_double import DRAFT_URL
from test_sql_source import sql_entry
from test_studio_query import ANNA, BEN, seed

from papaia_data.app import Services, create_app
from papaia_data.definitions.model import Ref, dataset_content, metric_content
from papaia_data.definitions.store import NewVersion
from papaia_data.health import HealthMonitor
from papaia_data.suggest.gateway import ModelGateway

CORRELATION = "5e2d7c1a-9b3f-4a6e-8d0c-1f2e3a4b5c6d"
QUESTION = "Wie hoch ist der Auftragswert je Region?"
CHOOSE = "Wählen Sie unten den Datensatz, zu dem Ihre Frage passt."
UNAVAILABLE = "Vorschlag nicht verfügbar. " + CHOOSE
DRAFT_NOTE = "Diese Kennzahl hat noch niemand geprüft. Die Zahlen können sich ändern."
NO_METRIC = "Zu Ihrer Auswahl gibt es noch keine Kennzahl."
STEP = re.compile(r"^/projects/(p-[0-9a-f]{16})/steps/([a-z]+)$")
ANALYSIS_ID = re.compile(r"^a-[0-9a-f]{16}$")
_CSRF = re.compile(r'name="pk_csrf" value="([^"]+)"')
_INPUT = re.compile(r"<(input|textarea)\b([^>]*)>")
_ATTR = re.compile(r'([a-z-]+)="([^"]*)"')
_ROW = re.compile(r'<th scope="row">([^<]*)</th>\s*<td class="pk-num"><data value="([^"]+)">')
_TITLE = re.compile(r"<title>([^<]+)</title>")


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
def catalog_file(tmp_path: Path) -> Path:
    return tmp_path / "services.json"


@pytest.fixture
def services(  # noqa: PLR0913, PLR0917 - pytest passes fixtures by position
    issuer: FakeIssuer,
    clock: FakeClock,
    rows: list[dict[str, Any]],
    catalog_file: Path,
    store: MemoryStore,
    model: ScriptModel,
) -> Services:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    wired = wire(monitor, issuer, audit=rows.append, catalog_file=catalog_file, store=store)
    return dataclasses.replace(wired, model=ModelGateway(model.url, "key-for-tests", timeout=2.0))


@pytest.fixture
def erp() -> ErpDouble:
    return ErpDouble(rights={ANNA: Rights(frozenset(REGIONS)), BEN: Rights(frozenset(REGIONS))})


@pytest.fixture
def address(services: Services, clock: FakeClock, erp: ErpDouble) -> Iterator[str]:
    server = ToolServer("mcp-mssql", services.sign_in.identity.keys, clock=clock, tools=erp.tools())
    yield from serve(server)


@pytest.fixture
def app(services: Services, catalog_file: Path, address: str) -> Any:
    write_catalog(catalog_file, [sql_entry(address)])
    return create_app(services)


def browser(app: Any, issuer: FakeIssuer, sub: str = ANNA) -> TestClient:
    """A browser signed in to Data's own interface as `sub` with `data-member`."""
    client = TestClient(app, base_url=PUBLIC, follow_redirects=False)
    client.headers["X-Papaia-Correlation-Id"] = CORRELATION
    sign_in(client, issuer, sub)
    return client


def sign_in(client: TestClient, issuer: FakeIssuer, sub: str = ANNA) -> None:
    issuer.person_roles = ["data-member"]
    started = client.get("/auth/login", params={"next": "/"})
    finished = client.get(
        "/auth/callback", params=issuer.authorize(started.headers["location"], sub=sub)
    )
    assert finished.status_code == 303, finished.text


@pytest.fixture
def client(app: Any, issuer: FakeIssuer) -> TestClient:
    return browser(app, issuer)


# --- helpers --------------------------------------------------------------------


def page(client: TestClient, path: str) -> str:
    shown = client.get(path, headers={"Accept": "text/html"})
    assert shown.status_code == 200, (path, shown.status_code, shown.text[:400])
    return unescape(shown.text)


def submit(client: TestClient, path: str, **fields: str) -> Any:
    """Submit a form of the page at `path` with the page's CSRF token, as a browser does."""
    token = _CSRF.search(client.get(path, headers={"Accept": "text/html"}).text)
    assert token is not None, path
    return client.post(
        path, data={"pk_csrf": token.group(1), **fields}, headers={"Accept": "text/html"}
    )


def moved(answer: Any) -> tuple[str, str]:
    """Project id and step of a redirect to a step page."""
    assert answer.status_code == 303, (answer.status_code, answer.text[:400])
    match = STEP.match(answer.headers["location"])
    assert match is not None, answer.headers["location"]
    return match.group(1), match.group(2)


def step(project: str, name: str) -> str:
    return f"/projects/{project}/steps/{name}"


def text_fields(html: str) -> set[str]:
    """Names of the fields a person types into (no hidden field, choice or button)."""
    names = set()
    for tag, raw in _INPUT.findall(html):
        attrs = dict(_ATTR.findall(raw))
        if tag == "textarea" or attrs.get("type", "text") in {"text", "search"}:
            names.add(attrs.get("name", ""))
    return names


def shown_values(html: str) -> dict[str, Decimal]:
    """Label and value of every row of the preview table."""
    return {label: Decimal(value) for label, value in _ROW.findall(html)}


def sums(erp: ErpDouble, sub: str, column: str) -> dict[str, Decimal]:
    found: dict[str, Decimal] = {}
    for row in erp.visible(sub):
        found[row[column]] = found.get(row[column], Decimal(0)) + row["Nettowert"]
    return found


def to_preview(client: TestClient, dimension: str = "region") -> str:
    """A project without a question, walked by hand to the preview; its id."""
    project, name = moved(submit(client, "/ask"))
    assert name == "dataset"
    assert moved(submit(client, step(project, "dataset"), dataset="auftraege")) == (
        project,
        "metric",
    )
    chosen = submit(client, step(project, "metric"), metric="auftragswert", dimension=dimension)
    assert moved(chosen) == (project, "preview")
    return project


def add_draft_metric(store: MemoryStore) -> None:
    import asyncio

    async def run() -> None:
        content = metric_content(
            {
                "title": "Anzahl Aufträge",
                "dataset": {"id": "auftraege", "version": 1},
                "aggregate": "count",
                "field": None,
                "dimensions_allowed": ["region"],
                "data_class": "internal",
            }
        )
        new = NewVersion(content, "internal", ANNA, (Ref("auftraege", 1),))
        await store.create("metric", "auftragsanzahl", new)

    asyncio.run(run())


def add_empty_dataset(store: MemoryStore) -> None:
    import asyncio

    from test_studio_query import DATASET

    async def run() -> None:
        content = dataset_content({**DATASET, "title": "Reklamationen"})
        await store.create("dataset", "reklamationen", NewVersion(content, "internal", ANNA))

    asyncio.run(run())


# --- DAT-01-A1: the whole way with mouse and keyboard, no SQL, no text but the title


def test_the_whole_way_needs_no_text_but_the_title(  # noqa: PLR0915 - one walk, step by step
    client: TestClient, erp: ErpDouble, rows: list[dict[str, Any]]
) -> None:
    typed: set[str] = set()
    start = page(client, "/ask")
    assert "Neue Frage" in start
    typed |= text_fields(start)

    project, name = moved(submit(client, "/ask"))
    assert name == "dataset"
    shown = page(client, step(project, "dataset"))
    assert "Worüber möchten Sie etwas wissen?" in shown
    assert "Auftraege" in shown
    typed |= text_fields(shown)

    assert moved(submit(client, step(project, "dataset"), dataset="auftraege"))[1] == "metric"
    shown = page(client, step(project, "metric"))
    assert "Auftragswert" in shown
    # Columns appear with their meaning, never with their technical name.
    assert "Region" in shown and ">region<" not in shown
    typed |= text_fields(shown)

    chosen = submit(client, step(project, "metric"), metric="auftragswert", dimension="region")
    assert moved(chosen)[1] == "preview"
    shown = page(client, step(project, "preview"))
    assert shown_values(shown) == sums(erp, ANNA, "Region")
    assert "SELECT" not in shown.upper().replace("SELECTED", "")
    typed |= text_fields(shown)

    titled = submit(client, step(project, "preview"), title="Auftragswert je Region")
    assert moved(titled)[1] == "confirm"
    shown = page(client, step(project, "confirm"))
    assert "Auftragswert je Region" in shown
    typed |= text_fields(shown)

    assert moved(submit(client, step(project, "confirm")))[1] == "handover"
    shown = page(client, step(project, "handover"))
    assert "Dashboard in Studio bauen" in shown
    typed |= text_fields(shown)

    assert moved(submit(client, step(project, "handover"))) == (project, "handover")
    shown = page(client, step(project, "handover"))
    assert DRAFT_URL in shown

    # Text fields offered: the optional question, the optional search of the
    # datasets and the title; the walk typed only the title.
    assert typed == {"question", "q", "title"}
    listing = client.get("/api/v1/projects").json()["projects"]
    assert [(p["id"], p["step"], p["state"]) for p in listing] == [
        (project, "handover", "entwurf_in_studio")
    ]
    analysis = listing[0]["analysis"]
    assert ANALYSIS_ID.match(analysis["id"]), analysis
    assert analysis["id"] != project
    assert analysis["version"] == 1
    # Every write of the walk left a row with the correlation id; never a text.
    writes = [r for r in rows if r.get("operation") in {"ask_question", "save_project"}]
    assert len(writes) == 6
    assert all(r["correlation_id"] == CORRELATION for r in writes)
    assert all(r["object_ref"] == {"type": "project", "id": project} for r in writes)
    # The reached step is a fixed word in the field the audit schema knows (#14).
    steps = [r["detail"]["objects"] for r in writes]
    assert steps[0] == ["step.dataset"] and steps[-1] == ["step.handover"]
    assert not any("Auftragswert je Region" in str(r) for r in rows)
    assert any(r.get("operation") == "create_analysis" for r in rows)
    assert any(r.get("operation") == "hand_over_analysis" for r in rows)


def test_a_question_with_a_proposal_leads_to_the_checked_metric(
    client: TestClient, rows: list[dict[str, Any]]
) -> None:
    project, name = moved(submit(client, "/ask", question=QUESTION))
    assert name == "question"
    shown = page(client, step(project, "question"))
    assert QUESTION in shown
    assert "„Auftragswert“ je „Region“" in shown
    assert "Ausgeführt wird erst nach Ihrer Bestätigung." in shown
    assert not any(r.get("tool") for r in rows), "nothing runs before the confirmation"

    assert moved(submit(client, step(project, "question"), action="accept"))[1] == "metric"
    shown = page(client, step(project, "metric"))
    # The proposal is preselected: metric and dimension.
    assert re.search(r'<option value="region" selected', shown)
    assert not any(QUESTION in str(r) for r in rows)


# --- DAT-01-A2: without a model the way is complete --------------------------------


def test_without_a_model_the_question_offers_the_choice_by_hand(
    services: Services, catalog_file: Path, address: str, issuer: FakeIssuer, erp: ErpDouble
) -> None:
    write_catalog(catalog_file, [sql_entry(address)])
    client = browser(create_app(dataclasses.replace(services, model=None)), issuer)

    project, name = moved(submit(client, "/ask", question=QUESTION))
    assert name == "question"
    shown = page(client, step(project, "question"))
    assert UNAVAILABLE in shown
    # The datasets to choose from stand below the sentence.
    assert shown.index(UNAVAILABLE) < shown.index("Auftraege")
    assert 'name="dataset"' in shown

    chosen = submit(client, step(project, "dataset"), dataset="auftraege")
    assert moved(chosen)[1] == "metric"
    chosen = submit(client, step(project, "metric"), metric="auftragswert", dimension="region")
    assert moved(chosen)[1] == "preview"
    shown = page(client, step(project, "preview"))
    assert shown_values(shown) == sums(erp, ANNA, "Region")
    assert moved(submit(client, step(project, "preview"), title="Ohne Modell"))[1] == "confirm"
    assert moved(submit(client, step(project, "confirm")))[1] == "handover"


# --- DAT-01-A3: back and forth without a second project ---------------------------


def test_going_back_and_changing_the_dimension_updates_the_preview(
    client: TestClient, erp: ErpDouble
) -> None:
    project = to_preview(client)
    page(client, step(project, "preview"))
    # Two steps back, the earlier choices are still there.
    assert "checked" in page(client, step(project, "dataset"))
    shown = page(client, step(project, "metric"))
    assert re.search(r'<option value="region" selected', shown)

    changed = submit(client, step(project, "metric"), metric="auftragswert", dimension="kanal")
    assert moved(changed) == (project, "preview")
    shown = page(client, step(project, "preview"))
    assert shown_values(shown) == sums(erp, ANNA, "Kanal")
    assert "Nord" not in shown

    assert [p["id"] for p in client.get("/api/v1/projects").json()["projects"]] == [project]


def test_a_later_step_than_the_reached_one_leads_to_the_reached_step(
    client: TestClient,
) -> None:
    project, _ = moved(submit(client, "/ask"))
    answer = client.get(step(project, "confirm"), headers={"Accept": "text/html"})
    assert moved(answer) == (project, "dataset")


def test_a_confirmed_change_is_a_new_version_of_the_same_analysis(client: TestClient) -> None:
    project = to_preview(client)
    submit(client, step(project, "preview"), title="Erste Fassung")
    submit(client, step(project, "confirm"))
    submit(client, step(project, "metric"), metric="auftragswert", dimension="kanal")
    submit(client, step(project, "preview"), title="Zweite Fassung")
    submit(client, step(project, "confirm"))

    (shown,) = client.get("/api/v1/projects").json()["projects"]
    first = shown["analysis"]["id"]
    assert shown["analysis"] == {"id": first, "version": 2}
    analysis = client.get(f"/api/v1/analyses/{first}/versions/2").json()
    assert analysis["dimensions"] == ["kanal"]
    assert analysis["title"] == "Zweite Fassung"


def confirmed(client: TestClient) -> tuple[str, dict[str, Any]]:
    """A project walked to the handover with dimension region; its id and its analysis."""
    project = to_preview(client)
    submit(client, step(project, "preview"), title="Erste Fassung")
    assert moved(submit(client, step(project, "confirm"))) == (project, "handover")
    analysis = client.get(f"/api/v1/projects/{project}").json()["analysis"]
    return project, analysis


KANAL = {"dataset": "auftraege", "metric": "auftragswert", "dimension": "kanal"}
REGION = {"dataset": "auftraege", "metric": "auftragswert", "dimension": "region"}


@pytest.mark.parametrize(
    "body",
    [
        {"selection": KANAL, "step": "handover"},
        {"selection": KANAL, "step": "confirm"},
        {"title": "Andere Fassung", "step": "handover"},
    ],
)
def test_a_changed_choice_after_the_confirmation_cannot_skip_it(
    client: TestClient, body: dict[str, Any]
) -> None:
    project, analysis = confirmed(client)
    answer = client.patch(f"/api/v1/projects/{project}", json=body)
    assert answer.status_code == 422, answer.text
    assert answer.json()["code"] == "PK-INPUT-001"
    kept = client.get(f"/api/v1/projects/{project}").json()
    assert (kept["step"], kept["selection"]["dimension"]) == ("handover", "region")
    assert kept["analysis"] == analysis


@pytest.mark.parametrize("body", [{"selection": KANAL}, {"title": "Andere Fassung"}])
def test_a_changed_choice_after_the_confirmation_moves_back_to_the_preview(
    client: TestClient, body: dict[str, Any]
) -> None:
    project, _ = confirmed(client)
    answer = client.patch(f"/api/v1/projects/{project}", json=body)
    assert answer.status_code == 200, answer.text
    assert answer.json()["step"] == "preview"
    # The handover is not reachable until the changed choice is confirmed again.
    shown = client.get(step(project, "handover"), headers={"Accept": "text/html"})
    assert moved(shown) == (project, "preview")
    assert submit(client, step(project, "preview"), title="Erste Fassung").status_code == 303
    token = _CSRF.search(page(client, step(project, "preview")))
    assert token is not None
    handed = client.post(
        step(project, "handover"),
        data={"pk_csrf": token.group(1)},
        headers={"Accept": "text/html"},
    )
    assert handed.status_code == 422


def test_the_confirmed_choice_unchanged_may_go_on_to_the_handover(client: TestClient) -> None:
    project, analysis = confirmed(client)
    answer = client.patch(
        f"/api/v1/projects/{project}", json={"selection": REGION, "step": "handover"}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["step"] == "handover"
    assert answer.json()["analysis"] == analysis


def test_another_person_cannot_take_the_analysis_of_a_project_first(
    app: Any, client: TestClient, issuer: FakeIssuer
) -> None:
    project = to_preview(client)
    submit(client, step(project, "preview"), title="Erste Fassung")
    other = browser(app, issuer, BEN)
    taken = other.post(
        "/api/v1/analyses",
        json={
            "id": project,
            "title": "Fremd",
            "metrics": [{"id": "auftragswert", "version": 1}],
            "dimensions": [],
            "filters": [],
            "chart": "kachel",
        },
    )
    assert taken.status_code == 201, taken.text

    assert moved(submit(client, step(project, "confirm"))) == (project, "handover")
    analysis = client.get(f"/api/v1/projects/{project}").json()["analysis"]
    assert analysis["id"] != project
    assert ANALYSIS_ID.match(analysis["id"])
    assert analysis["version"] == 1


def test_an_unchanged_confirmation_with_another_data_class_is_a_new_version(
    client: TestClient, store: MemoryStore
) -> None:
    project, analysis = confirmed(client)
    key = ("analysis", analysis["id"], 1)
    store.versions[key] = dataclasses.replace(store.versions[key], data_class="confidential")

    assert moved(submit(client, step(project, "confirm"))) == (project, "handover")
    again = client.get(f"/api/v1/projects/{project}").json()["analysis"]
    assert again == {"id": analysis["id"], "version": 2}
    assert store.versions[("analysis", analysis["id"], 2)].data_class == "internal"


def test_an_unchanged_confirmation_keeps_the_version(client: TestClient) -> None:
    project, analysis = confirmed(client)
    assert moved(submit(client, step(project, "confirm"))) == (project, "handover")
    assert client.get(f"/api/v1/projects/{project}").json()["analysis"] == analysis


# --- DAT-01-A4: reviewed before unreviewed ----------------------------------------


def test_the_reviewed_metric_stands_before_the_draft_with_its_note(
    client: TestClient, store: MemoryStore
) -> None:
    add_draft_metric(store)
    project, _ = moved(submit(client, "/ask"))
    submit(client, step(project, "dataset"), dataset="auftraege")
    shown = page(client, step(project, "metric"))

    assert shown.index("Auftragswert") < shown.index("Anzahl Aufträge")
    assert shown.count(DRAFT_NOTE) == 1
    assert shown.index("Anzahl Aufträge") < shown.index(DRAFT_NOTE)


def test_a_dataset_without_a_metric_offers_the_request(
    client: TestClient, store: MemoryStore, rows: list[dict[str, Any]]
) -> None:
    add_empty_dataset(store)
    project, _ = moved(submit(client, "/ask"))
    submit(client, step(project, "dataset"), dataset="reklamationen")
    shown = page(client, step(project, "metric"))
    assert NO_METRIC in shown
    assert "Kennzahl anfragen" in shown

    assert moved(submit(client, step(project, "metric"), action="request")) == (project, "metric")
    shown = page(client, step(project, "metric"))
    assert "Ihre Anfrage ist bei" in shown
    assert "Meine Vorhaben" in shown
    (listed,) = client.get("/api/v1/projects").json()["projects"]
    assert listed["state"] == "wartet_auf_kennzahl"
    assert any(r.get("operation") == "request_metric" for r in rows)


# --- DAT-01-A5: the project outlives the session, for its owner only --------------


def test_the_project_keeps_the_reached_step_and_only_its_owner_sees_it(
    app: Any, client: TestClient, issuer: FakeIssuer
) -> None:
    project = to_preview(client)
    assert client.post("/auth/logout").status_code == 303
    assert client.get("/projects", headers={"Accept": "text/html"}).status_code == 303

    sign_in(client, issuer)
    shown = page(client, "/projects")
    assert "Meine Vorhaben" in shown
    assert f'href="{step(project, "preview")}"' in shown
    assert "Vorschau" in shown

    other = browser(app, issuer, BEN)
    assert project not in page(other, "/projects")
    assert other.get("/api/v1/projects").json() == {"projects": []}
    for path in (step(project, "preview"), step(project, "question")):
        assert other.get(path, headers={"Accept": "text/html"}).status_code == 404
    assert other.get(f"/api/v1/projects/{project}").status_code == 404
    refused = other.patch(f"/api/v1/projects/{project}", json={"title": "Fremd"})
    assert refused.status_code == 404
    token = _CSRF.search(page(other, "/projects"))
    assert token is not None
    posted = other.post(
        step(project, "preview"), data={"pk_csrf": token.group(1), "title": "Fremd"}
    )
    assert posted.status_code == 404
    assert client.get(f"/api/v1/projects/{project}").json()["title"] != "Fremd"


# --- input at the boundary -------------------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"dataset": "auftraege", "extra": "x"},
        {"dataset": "UNBEKANNT"},
        {"dataset": "gibt-es-nicht"},
        {},
    ],
)
def test_a_wrong_choice_is_refused_and_changes_nothing(
    client: TestClient, fields: dict[str, str]
) -> None:
    project, _ = moved(submit(client, "/ask"))
    answer = submit(client, step(project, "dataset"), **fields)
    assert answer.status_code == 422
    assert 'class="pk-error"' in answer.text
    assert client.get(f"/api/v1/projects/{project}").json()["step"] == "dataset"


def test_a_dimension_the_metric_does_not_allow_is_refused(client: TestClient) -> None:
    project, _ = moved(submit(client, "/ask"))
    submit(client, step(project, "dataset"), dataset="auftraege")
    answer = submit(client, step(project, "metric"), metric="auftragswert", dimension="kundeid")
    assert answer.status_code == 422


def test_a_form_without_the_csrf_token_is_refused(client: TestClient) -> None:
    project, _ = moved(submit(client, "/ask"))
    answer = client.post(
        step(project, "dataset"), data={"dataset": "auftraege"}, headers={"Accept": "text/html"}
    )
    assert answer.status_code == 422
    assert client.get(f"/api/v1/projects/{project}").json()["selection"] == {}


def test_an_unknown_step_or_project_is_not_found(client: TestClient) -> None:
    project, _ = moved(submit(client, "/ask"))
    for path in (
        step(project, "studio"),
        step("p-0000000000000000", "dataset"),
        "/projects/x/steps/dataset",
    ):
        assert client.get(path, headers={"Accept": "text/html"}).status_code == 404


def test_a_too_long_question_is_refused(client: TestClient) -> None:
    answer = submit(client, "/ask", question="x" * 501)
    assert answer.status_code == 422
    assert client.get("/api/v1/projects").json() == {"projects": []}


# --- the API of the projects ------------------------------------------------------


def test_the_api_creates_reads_and_moves_own_projects(client: TestClient) -> None:
    created = client.post("/api/v1/projects", json={"title": "Umsatz", "question": QUESTION})
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["step"] == "question"
    assert project["question"] == QUESTION

    moved_on = client.patch(
        f"/api/v1/projects/{project['id']}",
        json={
            "selection": {"dataset": "auftraege", "metric": "auftragswert", "dimension": "region"}
        },
    )
    assert moved_on.status_code == 200, moved_on.text
    assert moved_on.json()["step"] == "preview"
    assert moved_on.json()["selection"] == {
        "dataset": {"id": "auftraege", "version": 1},
        "metric": {"id": "auftragswert", "version": 1},
        "dimension": "region",
    }
    assert client.get(f"/api/v1/projects/{project['id']}").json()["step"] == "preview"


@pytest.mark.parametrize(
    "body",
    [
        {"owner": PERSON},
        {"title": ""},
        {"title": "x" * 201},
        {"step": "handover"},
        {"selection": {"dataset": "auftraege", "sql": "SELECT 1"}},
        {"selection": {"metric": "auftragswert"}},
        {"selection": {"dataset": "auftraege", "metric": "auftragswert", "dimension": "kundeid"}},
    ],
)
def test_the_api_refuses_what_the_dialog_does_not_know(
    client: TestClient, body: dict[str, Any]
) -> None:
    project = client.post("/api/v1/projects", json={}).json()
    answer = client.patch(f"/api/v1/projects/{project['id']}", json=body)
    assert answer.status_code == 422, answer.text
    assert answer.json()["code"] == "PK-INPUT-001"


# --- accessibility ----------------------------------------------------------------


def test_every_step_page_passes_the_baseline(client: TestClient) -> None:
    project = to_preview(client)
    submit(client, step(project, "preview"), title="Barrierefrei")
    submit(client, step(project, "confirm"))
    paths = [
        "/ask",
        "/projects",
        *(
            step(project, s)
            for s in ("question", "dataset", "metric", "preview", "confirm", "handover")
        ),
    ]
    for path in paths:
        shown = client.get(path, headers={"Accept": "text/html"}).text
        title = _TITLE.search(shown)
        assert title is not None, path
        assert title.group(1).endswith(" – Data – papaia"), path
        assert problems(shown, lang="de", title=unescape(title.group(1))) == [], path


# --- the steps from kit components (DATA-034; PLT-76, PLT-75) ----------------------


def _main_of(html: str) -> str:
    match = re.search(r'<main id="pk-main"[^>]*>(.*?)</main>', html, re.S)
    assert match is not None
    return match.group(1)


def test_the_steps_are_a_kit_list_with_the_current_step_marked(client: TestClient) -> None:
    project = to_preview(client)
    main = _main_of(page(client, step(project, "preview")))
    steps = re.search(r'<nav aria-label="Schritte">\s*<ol class="pk-list"(.*?)</ol>', main, re.S)
    assert steps is not None
    rows = re.findall(r'<li class="pk-list-row"[^>]*>(.*?)</li>', steps.group(1), re.S)
    assert len(rows) == 6
    # Reached steps are links with the done symbol, the current one is marked, later ones are text.
    assert 'data-pk-symbol="circle-check"' in rows[1] and 'class="pk-list-link"' in rows[1]
    assert '<span aria-current="step"><strong>Vorschau</strong></span>' in rows[3]
    assert 'data-pk-symbol="arrow-right"' in rows[3]
    assert "pk-list-link" not in rows[5] and "Übergabe" in rows[5]


def test_the_question_is_a_kit_field(client: TestClient) -> None:
    main = _main_of(page(client, "/ask"))
    assert '<form class="pk-form" method="post" action="/ask">' in main
    assert re.search(
        r'<div class="pk-field">\s*<label for="question">Ihre Frage \(freiwillig\)</label>\s*'
        r'<textarea id="question" name="question" maxlength="500" rows="3"'
        r' aria-describedby="question-hint"',
        main,
    )
    assert '<p id="question-hint">Ohne Frage wählen Sie im nächsten Schritt selbst aus.</p>' in main


def test_the_dataset_step_uses_the_kit_field_patterns(client: TestClient) -> None:
    project, _ = moved(submit(client, "/ask"))
    main = _main_of(page(client, step(project, "dataset")))
    assert (
        f'<form class="pk-form" method="get" action="{step(project, "dataset")}" role="search">'
        in main
    )
    assert '<input type="search" id="search" name="q"' in main
    group = re.search(
        r'<fieldset class="pk-field" role="radiogroup" aria-required="true">(.*?)</fieldset>',
        main,
        re.S,
    )
    assert group is not None
    assert "<legend>Datensatz (Pflicht)</legend>" in group.group(1)
    assert re.search(
        r'<label for="dataset-auftraege"><input type="radio" id="dataset-auftraege" name="dataset"'
        r' value="auftraege" required> Auftraege</label>',
        group.group(1),
    )


def test_the_metrics_are_cards_with_their_review_badge(
    client: TestClient, store: MemoryStore
) -> None:
    add_draft_metric(store)
    project, _ = moved(submit(client, "/ask"))
    submit(client, step(project, "dataset"), dataset="auftraege")
    main = _main_of(page(client, step(project, "metric")))
    head = re.search(
        r'<div class="pk-section-head">\s*<h2 id="metric-list">([^<]+)</h2>\s*'
        r'<span class="pk-section-count"><data value="(\d+)">',
        main,
    )
    assert head is not None and head.groups() == ("Datensatz: Auftraege", "2")
    cards = re.findall(
        r'<article class="pk-card" aria-labelledby="metric-([a-z-]+)">(.*?)</article>', main, re.S
    )
    assert [name for name, _ in cards] == ["auftragswert", "auftragsanzahl"]
    assert '<span class="pk-badge" data-pk-tone="success">' in cards[0][1]
    assert '<span class="pk-badge" data-pk-tone="warning">' in cards[1][1]
    assert '<form class="pk-form" method="post"' in cards[0][1]
    assert re.search(r'<select id="dimension-auftragswert" name="dimension"', cards[0][1])


def test_the_preview_table_scrolls_on_its_own_and_names_its_provenance(
    client: TestClient,
) -> None:
    project = to_preview(client)
    main = _main_of(page(client, step(project, "preview")))
    result = re.search(r'<section aria-labelledby="preview-result">(.*?)</section>', main, re.S)
    assert result is not None
    assert (
        '<h2 id="preview-result">„Auftragswert“ je „Region“ im Datensatz „Auftraege“.</h2>'
        in result.group(1)
    )
    meta = re.search(r'<p class="pk-section-description">(.*?)</p>', result.group(1), re.S)
    assert meta is not None
    assert meta.group(1).startswith("Nachweis: gelesen mit Ihren Rechten aus ")
    assert f"Kennung: <code>{CORRELATION}</code>" in meta.group(1)
    assert (
        '<div class="pk-table-scroll" tabindex="0" role="region"'
        ' aria-label="Vorschau, waagerecht rollbar">' in result.group(1)
    )
    assert '<input id="title" name="title" maxlength="120" required aria-required="true"' in main


def test_the_confirmation_is_the_kit_dialog_in_the_page(client: TestClient) -> None:
    project = to_preview(client)
    submit(client, step(project, "preview"), title="Auftragswert je Region")
    main = _main_of(page(client, step(project, "confirm")))
    dialog = re.search(
        r'<section class="pk-dialog" aria-labelledby="confirm-title"'
        r' aria-describedby="confirm-text">(.*?)</section>',
        main,
        re.S,
    )
    assert dialog is not None
    assert '<h2 id="confirm-title">Bestätigung</h2>' in dialog.group(1)
    assert '<dl class="pk-dl">' in dialog.group(1)
    assert "<dt>Kennzahl</dt><dd>Auftragswert (geprüft)</dd>" in dialog.group(1)
    assert '<p id="confirm-text">Mit der Bestätigung speichert Data' in dialog.group(1)
    assert '<div class="pk-dialog-actions">' in dialog.group(1)


def test_the_handover_names_integration_function_and_object(client: TestClient) -> None:
    project = to_preview(client)
    submit(client, step(project, "preview"), title="Auftragswert je Region")
    submit(client, step(project, "confirm"))
    main = _main_of(page(client, step(project, "handover")))
    dialog = re.search(
        r'<section class="pk-dialog" aria-labelledby="handover-title"'
        r' aria-describedby="handover-details">(.*?)</section>',
        main,
        re.S,
    )
    assert dialog is not None
    assert '<h2 id="handover-title">In Studio schreiben?</h2>' in dialog.group(1)
    assert '<dl id="handover-details" class="pk-confirm">' in dialog.group(1)
    assert '<dd data-pk-confirm="integration">Studio</dd>' in dialog.group(1)
    assert '<dd data-pk-confirm="function">Dashboard-Entwurf anlegen</dd>' in dialog.group(1)
    assert '<dd data-pk-confirm="object">Auftragswert je Region</dd>' in dialog.group(1)
    assert "Dashboard in Studio bauen" in dialog.group(1)
