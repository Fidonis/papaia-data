"""A question becomes a checked proposal, independent of the model (DAT-05, DAT-26; d&a 1.10, 4).

Every case runs against the scripted test model (`model_double`) over real
HTTP on 127.0.0.1, as Data's service would reach the model gateway: the
proposal is reproducible with the test model, the model only names ids, and
Data checks them against the person's own list before anything is shown. No
proposal is ever run here: running is the person's confirmed query.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from definitions_double import DATASET, METRIC, MemoryStore, body
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient
from identity_double import PERSON, PUBLIC, FakeClock, FakeIssuer
from identity_double import wire as wire_services
from model_double import (
    Drip,
    NoPattern,
    NoResponseFormat,
    ScriptModel,
    Slow,
    Status,
    Text,
    key_id,
    proposal,
    running,
)
from papaia_kit.conformance.model import load_model_needs, load_model_recording, run_model_suite
from starlette.concurrency import run_in_threadpool

from papaia_data import authz
from papaia_data.app import Services, create_app
from papaia_data.definitions.model import Ref
from papaia_data.definitions.store import NewVersion, StatusChange
from papaia_data.health import HealthMonitor
from papaia_data.suggest import document
from papaia_data.suggest.api import visible_metrics
from papaia_data.suggest.gateway import ALIAS, MAX_CONCURRENT, TIMEOUT, ModelGateway, load

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / "deploy" / "papaia-addon" / "papaia-app.yaml"
SCHEMA_FILE = ROOT / "schemas" / "data-suggestion-1.json"
CORRELATION = "7d1e2f3a-4b5c-4d6e-8f70-1a2b3c4d5e6f"
MODEL_KEY = "module-key-for-tests-only"
QUESTION = "Wie hoch ist der Auftragswert je Region?"
DISCARDED_MESSAGE = "Wählen Sie unten den Datensatz, zu dem Ihre Frage passt."
UNAVAILABLE_MESSAGE = "Vorschlag nicht verfügbar. " + DISCARDED_MESSAGE
# Written into definitions only a person who may not see them would know.
HIDDEN_TITLE = "Margenkennzahl Vorstand"


def _seeded() -> MemoryStore:
    store = MemoryStore()

    async def seed() -> None:
        await store.create("dataset", "auftraege", NewVersion(body(DATASET), "internal", PERSON))
        await store.create(
            "metric",
            "auftragswert",
            NewVersion(body(METRIC), "internal", PERSON, (Ref("auftraege", 1),)),
        )
        count = body(METRIC, title="Anzahl Aufträge", aggregate="count", field=None)
        count["fixed_filters"] = []
        count["dimensions_allowed"] = ["region"]
        count["synonyms"] = ["Auftragsanzahl"]
        await store.create(
            "metric",
            "auftragsanzahl",
            NewVersion(count, "internal", PERSON, (Ref("auftraege", 1),)),
        )
        hidden = body(METRIC, title=HIDDEN_TITLE, synonyms=["Vorstandsmarge"])
        await store.create(
            "metric", "marge", NewVersion(hidden, "internal", PERSON, (Ref("auftraege", 1),))
        )
        await store.set_status(
            "metric", "marge", 1, StatusChange("entwurf", "zurueckgezogen", "admin-1")
        )

    asyncio.run(seed())
    return store


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def model() -> Iterator[ScriptModel]:
    script = ScriptModel(
        rules=[
            ('"frage": "[^"]*je Region', proposal("auftragswert", "region")),
            ('"frage": "Anzahl', proposal("auftragsanzahl", None)),
            ('"frage": "[^"]*Wetter', proposal(None, None, abstain=True)),
        ]
    )
    with running(script) as served:
        yield served


@pytest.fixture
def gateway(model: ScriptModel) -> ModelGateway:
    return ModelGateway(model.url, MODEL_KEY, timeout=2.0)


@pytest.fixture
def store() -> MemoryStore:
    return _seeded()


@pytest.fixture
def services(
    issuer: FakeIssuer,
    clock: FakeClock,
    rows: list[dict[str, Any]],
    store: MemoryStore,
    gateway: ModelGateway,
) -> Services:
    async def up() -> bool:
        return True

    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    wired = wire_services(monitor, issuer, audit=rows.append, store=store)
    return dataclasses.replace(wired, model=gateway)


def _signed_in(services: Services, issuer: FakeIssuer) -> TestClient:
    """A browser with a session of Data's own interface, as a person with `data-member`."""
    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    issuer.person_roles = ["data-member"]
    started = client.get("/auth/login", params={"next": "/"})
    finished = client.get("/auth/callback", params=issuer.authorize(started.headers["location"]))
    assert finished.status_code == 303
    return client


@pytest.fixture
def client(services: Services, issuer: FakeIssuer) -> TestClient:
    return _signed_in(services, issuer)


def _person(issuer: FakeIssuer) -> dict[str, str]:
    return {"X-Papaia-Correlation-Id": CORRELATION}


def _ask(client: TestClient, issuer: FakeIssuer, question: str = QUESTION) -> Any:
    return client.post("/api/v1/suggest", json={"question": question}, headers=_person(issuer))


def _script(model: ScriptModel, reply: Any) -> None:
    """The reply to the standard question from now on."""
    model.rules.insert(0, ('"frage": "Wie hoch ist der Auftragswert', reply))


def _audit(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("operation") == "suggest_metric"]


# --- DAT-05-A1: a valid proposal is shown for confirmation, nothing runs ----------


def test_a_valid_proposal_is_shown_with_the_checked_query_and_an_explanation(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    answer = _ask(client, issuer)
    assert answer.status_code == 200
    assert answer.headers["Cache-Control"] == "no-store"
    result = answer.json()
    assert result["state"] == "proposal"
    assert result["confirmation_required"] is True
    found = result["proposal"]
    assert found["metric"] == {
        "id": "auftragswert",
        "version": 1,
        "title": "Auftragswert",
        "status": "ungeprueft",
    }
    assert found["dimension"] == {"id": "region", "name": "Vertriebsregion"}
    assert found["dataset"] == {"id": "auftraege", "version": 1, "title": "Aufträge"}
    # The query comes from the stored definition and the two checked ids only.
    assert found["query"] == {
        "method": "POST",
        "path": "/api/v1/metrics/auftragswert/versions/1/query",
        "body": {"dimensions": ["region"], "filters": []},
    }
    explanation = found["explanation"]
    assert "„Auftragswert“ je „Vertriebsregion“" in explanation
    assert "Summe von „Auftragswert netto“ (EUR)" in explanation
    assert "Datensatz „Aufträge“" in explanation
    assert "1 feste Bedingung der Kennzahl" in explanation
    assert "Diese Kennzahl hat noch niemand geprüft." in explanation
    assert explanation.endswith("Ausgeführt wird erst nach Ihrer Bestätigung.")
    # No number: nothing ran.
    assert "rows" not in json.dumps(result)
    (row,) = _audit(rows)
    assert row["result"] == "allowed"
    assert row["correlation_id"] == CORRELATION
    assert row["detail"] == {"objects": ["outcome.proposal"]}
    assert row["object_ref"] == {"type": "metric", "id": "auftragswert@1"}


def test_a_proposal_without_a_dimension_names_none(client: TestClient, issuer: FakeIssuer) -> None:
    result = _ask(client, issuer, "Anzahl der Aufträge").json()
    assert result["state"] == "proposal"
    assert result["proposal"]["dimension"] is None
    assert result["proposal"]["query"]["body"] == {"dimensions": [], "filters": []}
    assert result["proposal"]["explanation"].startswith("„Anzahl Aufträge“: Anzahl der Zeilen")


def test_the_proposal_is_reproducible_with_the_test_model(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel
) -> None:
    first, second = _ask(client, issuer).json(), _ask(client, issuer).json()
    assert first == second
    one, two = model.chats()
    assert one["body"] == two["body"]


# --- DAT-05-A2: an id that does not exist or is not visible is not taken over ----


@pytest.mark.parametrize(
    "named",
    [
        ("gibt-es-nicht", "region"),  # no such metric
        ("marge", "region"),  # withdrawn: not in the person's list
        ("auftragswert", "customer"),  # a field, but not an allowed dimension
        ("auftragswert", "erfunden"),  # no such field
    ],
)
def test_an_unknown_or_invisible_id_gives_the_choice_by_hand(
    client: TestClient,
    issuer: FakeIssuer,
    model: ScriptModel,
    rows: list[dict[str, Any]],
    named: tuple[str, str],
) -> None:
    metric, dimension = named
    _script(model, proposal(metric, dimension))
    result = _ask(client, issuer).json()
    assert result["state"] == "manual"
    assert result["reason"] == "discarded"
    assert result["message"] == DISCARDED_MESSAGE
    assert "proposal" not in result
    assert [d["id"] for d in result["datasets"]] == ["auftraege"]
    (row,) = _audit(rows)
    assert row["detail"] == {"objects": ["outcome.discarded", "reason.not_visible"]}
    assert row["object_ref"] is None
    assert metric not in json.dumps(row)


# --- DAT-05-A3: an abstention shows the choice by hand and no number --------------


def test_an_abstention_shows_the_choice_by_hand(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    result = _ask(client, issuer, "Wie wird das Wetter morgen?").json()
    assert result == {
        "state": "manual",
        "reason": "abstained",
        "message": DISCARDED_MESSAGE,
        "datasets": [{"id": "auftraege", "version": 1, "title": "Aufträge"}],
    }
    (row,) = _audit(rows)
    assert row["detail"] == {"objects": ["outcome.abstained"]}


# --- DAT-05-A4: anything but a suggestion document is discarded, without content --


INVALID_ANSWERS = [
    "Die passende Kennzahl ist der Auftragswert nach Region.",
    "SELECT SUM(order_value) FROM sales.orders GROUP BY region",
    '{"kennzahl": "auftragswert", "dimension": "region", "enthaltung": false, "sql": "SELECT 1"}',
    '```json\n{"kennzahl": "auftragswert", "dimension": "region", "enthaltung": false}\n```',
    '{"kennzahl": "auftragswert", "dimension": "region"}',
    '{"kennzahl": null, "dimension": "region", "enthaltung": false}',
    '{"kennzahl": "auftragswert", "dimension": null, "enthaltung": true}',
    '{"kennzahl": "Auftragswert; DROP", "dimension": null, "enthaltung": false}',
    '{"kennzahl": "auftragswert", "dimension": "region", "enthaltung": "nein"}',
    '[{"kennzahl": "auftragswert", "dimension": "region", "enthaltung": false}]',
    '{"kennzahl": "auftragswert", "dimension": "region", "enthaltung": false}'
    '{"kennzahl": "auftragswert", "dimension": "region", "enthaltung": false}',
    '{"kennzahl": "auftragswert", "dimension": "region", "enthaltung": NaN}',
    "",
    "{" + " " * 3000 + "}",
]


@pytest.mark.parametrize("content", INVALID_ANSWERS)
def test_an_invalid_answer_is_discarded_and_audited_without_its_content(
    client: TestClient,
    issuer: FakeIssuer,
    model: ScriptModel,
    rows: list[dict[str, Any]],
    content: str,
) -> None:
    _script(model, Text(content))
    result = _ask(client, issuer).json()
    assert result["state"] == "manual"
    assert result["reason"] == "discarded"
    assert result["message"] == DISCARDED_MESSAGE
    (row,) = _audit(rows)
    outcome, reason = row["detail"]["objects"]
    assert outcome == "outcome.discarded"
    assert reason in {"reason.not_a_document", "reason.schema", "reason.inconsistent"}
    recorded = json.dumps(row)
    for part in ("SELECT", "auftragswert", "Region", "sql", "kennzahl"):
        assert part not in recorded


def test_the_reader_takes_only_a_well_formed_document() -> None:
    assert document.read('  {"kennzahl": "a-1", "dimension": "x", "enthaltung": false}\n') == (
        document.Suggested("a-1", "x")
    )
    assert document.read('{"kennzahl": null, "dimension": null, "enthaltung": true}') == (
        document.Abstain()
    )
    assert document.read('{"kennzahl": "a-1\\n", "dimension": null, "enthaltung": false}') == (
        document.Invalid("schema")
    )
    assert document.read(None) == document.Invalid("not_a_document")


def test_the_schema_file_is_the_schema_the_service_checks_with() -> None:
    assert json.loads(SCHEMA_FILE.read_text(encoding="utf-8")) == document.SCHEMA
    assert document.SCHEMA["additionalProperties"] is False


def test_the_schema_of_the_request_is_the_schema_without_its_patterns() -> None:
    # A provider may refuse `pattern` in the schema of an answer (#15).
    assert "pattern" not in json.dumps(document.REQUEST_SCHEMA)
    expected = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    for field in ("kennzahl", "dimension"):
        del expected["properties"][field]["pattern"]
    assert expected == document.REQUEST_SCHEMA


# --- DAT-05-A5: the model hears the question and names the person may see -----------


def test_the_model_request_holds_only_the_question_and_visible_names(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel
) -> None:
    _ask(client, issuer)
    (row,) = model.chats()
    request = row["body"]
    sent = json.dumps(request["messages"], ensure_ascii=False)
    assert QUESTION in sent
    for name in ("Auftragswert", "Summe der Auftragswerte", "Umsatz im Auftragseingang"):
        assert name in sent
    for name in ("Anzahl Aufträge", "Auftragsanzahl", "Vertriebsregion", "Auftragsdatum"):
        assert name in sent
    # Not visible: a withdrawn metric. Never sent: technical names of the source,
    # values of fixed conditions, fields that are not dimensions, persons, tokens.
    for never in (
        HIDDEN_TITLE,
        "Vorstandsmarge",
        "marge",
        "sales.orders",
        "mcp.mssql",
        "storniert",
        "order_value",
        "Kundennummer",
        PERSON,
        "Bearer",
    ):
        assert never not in sent
    catalog = json.loads(request["messages"][-1]["content"])["kennzahlen"]
    assert [m["id"] for m in catalog] == ["auftragsanzahl", "auftragswert"]
    assert catalog[1] == {
        "id": "auftragswert",
        "titel": "Auftragswert",
        "beschreibung": "Summe der Auftragswerte",
        "synonyme": ["Umsatz im Auftragseingang"],
        "dimensionen": [
            {"id": "region", "name": "Vertriebsregion"},
            {"id": "order_date", "name": "Auftragsdatum"},
        ],
    }


def test_the_list_reads_each_dataset_version_once(store: MemoryStore) -> None:
    looked_up: list[tuple[str, str, int]] = []
    version = store.version

    async def counted(kind: Any, object_id: str, number: int) -> Any:
        looked_up.append((kind, object_id, number))
        return await version(kind, object_id, number)

    store.version = counted  # type: ignore[method-assign]
    listed = asyncio.run(visible_metrics(store))
    assert [item.metric.id for item in listed] == ["auftragsanzahl", "auftragswert"]
    assert looked_up == [("dataset", "auftraege", 1)]


def test_the_request_uses_the_alias_the_schema_and_no_person_reference(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel
) -> None:
    _ask(client, issuer)
    (row,) = model.chats()
    request = row["body"]
    assert request["model"] == ALIAS == "papaia-structured"
    assert request["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "data_suggestion",
            "schema": document.REQUEST_SCHEMA,
            "strict": True,
        },
    }
    assert set(request) == {"model", "messages", "response_format", "temperature", "max_tokens"}
    assert request["temperature"] == 0
    assert "user" not in request and "metadata" not in request


# --- DAT-26-A2: a gateway that refuses structured output -----------------------------


@pytest.mark.parametrize("code", [400, 502])
def test_a_refused_response_format_is_retried_once_without_it(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel, code: int
) -> None:
    _script(model, NoResponseFormat(proposal("auftragswert", "region"), code))
    result = _ask(client, issuer).json()
    assert result["state"] == "proposal"
    first, second = model.chats()
    assert first["status"] == code and "response_format" in first["body"]
    assert second["status"] == 200 and "response_format" not in second["body"]
    assert {k: v for k, v in first["body"].items() if k != "response_format"} == second["body"]


def test_a_provider_that_refuses_patterns_answers_the_first_request(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel
) -> None:
    _script(model, NoPattern(proposal("auftragswert", "region")))
    assert _ask(client, issuer).json()["state"] == "proposal"
    (chat,) = model.chats()
    assert chat["status"] == 200 and "response_format" in chat["body"]


@pytest.mark.parametrize("name", ["Auftragswert", "auftragswert;drop", "a b", "auftragswert\n"])
def test_a_name_outside_the_pattern_is_discarded_after_the_answer(
    client: TestClient,
    issuer: FakeIssuer,
    model: ScriptModel,
    rows: list[dict[str, Any]],
    name: str,
) -> None:
    _script(model, proposal(name, None))
    result = _ask(client, issuer).json()
    assert (result["state"], result["reason"]) == ("manual", "discarded")
    (row,) = _audit(rows)
    assert row["detail"] == {"objects": ["outcome.discarded", "reason.schema"]}


@pytest.mark.parametrize("code", [400, 502])
def test_a_second_refusal_is_not_repeated(
    client: TestClient,
    issuer: FakeIssuer,
    model: ScriptModel,
    rows: list[dict[str, Any]],
    code: int,
) -> None:
    _script(model, Status(code))
    result = _ask(client, issuer).json()
    assert (result["state"], result["reason"]) == ("manual", "unavailable")
    assert result["message"] == UNAVAILABLE_MESSAGE
    assert len(model.chats()) == 2
    (row,) = _audit(rows)
    assert row["detail"] == {"objects": ["outcome.unavailable"]}


# --- DAT-26-A3: no answer or 5xx: the choice by hand, nothing else breaks -----------


@pytest.mark.parametrize("code", [500, 503, 429, 401])
def test_an_error_of_the_gateway_falls_back_to_the_choice_by_hand(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel, code: int
) -> None:
    _script(model, Status(code))
    result = _ask(client, issuer).json()
    assert (result["state"], result["reason"]) == ("manual", "unavailable")
    assert len(model.chats()) == 1


def test_no_answer_within_the_time_limit_falls_back_while_other_routes_answer(
    issuer: FakeIssuer, services: Services, model: ScriptModel
) -> None:
    assert TIMEOUT == 20.0
    _script(model, Slow(1.5, proposal("auftragswert", "region")))
    fast = dataclasses.replace(services, model=ModelGateway(model.url, MODEL_KEY, timeout=0.4))
    client = _signed_in(fast, issuer)
    outcome: dict[str, Any] = {}

    def ask() -> None:
        outcome["answer"] = _ask(client, issuer).json()

    asking = threading.Thread(target=ask)
    asking.start()
    listed = client.get("/api/v1/metrics", headers=_person(issuer))
    asking.join(timeout=10)
    assert listed.status_code == 200
    assert (outcome["answer"]["state"], outcome["answer"]["reason"]) == ("manual", "unavailable")


def test_without_a_model_nothing_is_sent_and_the_choice_is_by_hand(
    issuer: FakeIssuer, services: Services, model: ScriptModel, rows: list[dict[str, Any]]
) -> None:
    client = _signed_in(dataclasses.replace(services, model=None), issuer)
    result = _ask(client, issuer).json()
    assert (result["state"], result["reason"]) == ("manual", "unavailable")
    assert result["message"] == UNAVAILABLE_MESSAGE
    assert model.recording == []
    (row,) = _audit(rows)
    assert row["detail"] == {"objects": ["outcome.unavailable"]}


def _asked(gateway: ModelGateway, count: int) -> list[BaseException | str]:
    """`count` questions at the same time in one event loop, as the service asks them."""

    async def all_of_them() -> list[BaseException | str]:
        asks = [gateway.ask([{"role": "user", "content": f"{i}"}]) for i in range(count)]
        return await asyncio.gather(*asks, return_exceptions=True)

    return asyncio.run(all_of_them())


def test_an_unreachable_gateway_falls_back() -> None:
    gateway = ModelGateway("http://127.0.0.1:9/v1", MODEL_KEY, timeout=0.5)
    (outcome,) = _asked(gateway, 1)
    assert isinstance(outcome, OSError)


def test_a_slowly_sending_gateway_is_cut_off_at_the_time_limit(model: ScriptModel) -> None:
    # Every piece arrives well within the limit, the whole answer does not.
    model.default = Drip(0.1, proposal(None, None, abstain=True))
    gateway = ModelGateway(model.url, MODEL_KEY, timeout=0.5)
    started = time.monotonic()
    (outcome,) = _asked(gateway, 1)
    assert isinstance(outcome, OSError)
    assert time.monotonic() - started < 1.0


# --- DAT-26-A5: Data's key on every request, never more than two at a time -----------


def test_every_request_carries_datas_key(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel
) -> None:
    _ask(client, issuer)
    _ask(client, issuer, "Wie wird das Wetter morgen?")
    assert {row["key_id"] for row in model.recording} == {key_id(f"Bearer {MODEL_KEY}")}
    assert all("authorization" not in row["headers"] for row in model.recording)


def test_never_more_than_two_requests_at_the_same_time(model: ScriptModel) -> None:
    assert MAX_CONCURRENT == 2
    model.default = Slow(0.3, proposal(None, None, abstain=True))
    gateway = ModelGateway(model.url, MODEL_KEY, timeout=5.0)
    outcomes = _asked(gateway, 6)
    assert all(isinstance(outcome, str) for outcome in outcomes)
    assert len(model.chats()) == 6
    assert model.most_in_flight == 2


def test_a_waiting_request_gives_up_at_the_time_limit(model: ScriptModel) -> None:
    model.default = Slow(1.0, proposal(None, None, abstain=True))
    gateway = ModelGateway(model.url, MODEL_KEY, timeout=0.3)
    started = time.monotonic()
    outcomes = _asked(gateway, 3)
    # Two reached the model and timed out; the third never got a slot.
    assert all(isinstance(outcome, OSError) for outcome in outcomes)
    assert len(model.chats()) <= 2
    assert time.monotonic() - started < 0.9


def test_waiting_suggestions_leave_the_worker_threads_to_other_routes(
    issuer: FakeIssuer, services: Services, model: ScriptModel
) -> None:
    """More waiting suggestions than worker threads: a route on a worker thread still answers.

    The source calls, Studio's fetch and the archive run on the shared worker
    threads; a hanging gateway must not take them (DAT-26-A3).
    """
    model.default = Slow(3.0, proposal(None, None, abstain=True))
    _script(model, Slow(3.0, proposal("auftragswert", "region")))
    hanging = dataclasses.replace(services, model=ModelGateway(model.url, MODEL_KEY, timeout=2.0))
    app = create_app(hanging)

    async def on_a_worker_thread() -> PlainTextResponse:
        return PlainTextResponse(await run_in_threadpool(lambda: "ok"))

    app.add_api_route("/test-only/worker-thread", on_a_worker_thread)
    waiting = 45  # more than the 40 worker threads of the event loop
    with TestClient(app, base_url=PUBLIC, follow_redirects=False) as client:
        issuer.person_roles = ["data-member"]
        started = client.get("/auth/login", params={"next": "/"})
        client.get("/auth/callback", params=issuer.authorize(started.headers["location"]))
        answers: list[Any] = []
        askers = [
            threading.Thread(target=lambda: answers.append(_ask(client, issuer)))
            for _ in range(waiting)
        ]
        for asker in askers:
            asker.start()
        time.sleep(0.5)
        asking_the_model = model.in_flight
        before = time.monotonic()
        probe = client.get("/test-only/worker-thread")
        took = time.monotonic() - before
        for asker in askers:
            asker.join(timeout=15)
    assert probe.text == "ok"
    assert took < 0.5
    assert len(answers) == waiting
    assert {answer.json()["reason"] for answer in answers} == {"unavailable"}
    assert asking_the_model == MAX_CONCURRENT


# --- the kit's model suite over the recording (M-03, DAT-26-A4) --------------------


def test_every_recorded_request_passes_the_kits_model_suite(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel, tmp_path: Path
) -> None:
    _ask(client, issuer)
    _ask(client, issuer, "Anzahl der Aufträge")
    _ask(client, issuer, "Wie wird das Wetter morgen?")
    _script(model, NoResponseFormat(proposal("auftragswert", "region")))
    _ask(client, issuer)
    manifest = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    needs = load_model_needs(manifest)
    assert needs == {ALIAS: frozenset({"chat", "json_schema"})}
    recording = load_model_recording(model.ndjson())
    result = run_model_suite(recording, needs)
    assert result.ok, [(c.group, c.name, c.failures) for c in result.failed]
    assert len(recording) == 5


def test_the_console_entry_declares_the_model_need() -> None:
    manifest = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    (console,) = [e for e in manifest["exposes"] if e["id"] == authz.CATALOG_ID]
    assert console["models"] == {
        "needs": [
            {
                "alias": ALIAS,
                "features": ["chat", "json_schema"],
                "min_context": 8192,
                "max_class": "internal",
            }
        ]
    }
    assert "litellm" in manifest["networks"]["attach"]


# --- the boundary: input, rights ----------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 501},
        {"question": "Zeile\x00Null"},
        {"question": 42},
        {"question": QUESTION, "model": "anderes"},
        [QUESTION],
    ],
)
def test_a_malformed_request_is_refused_before_the_model_is_asked(
    client: TestClient, issuer: FakeIssuer, model: ScriptModel, payload: object
) -> None:
    answer = client.post("/api/v1/suggest", json=payload, headers=_person(issuer))
    assert answer.status_code == 422
    assert answer.json()["code"] == "PK-INPUT-001"
    assert model.recording == []


def test_a_request_without_a_person_is_refused(services: Services, model: ScriptModel) -> None:
    anonymous = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    answer = anonymous.post("/api/v1/suggest", json={"question": QUESTION})
    assert answer.status_code == 401
    assert model.recording == []


def test_a_person_without_a_data_role_is_refused(
    services: Services, issuer: FakeIssuer, model: ScriptModel, rows: list[dict[str, Any]]
) -> None:
    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    issuer.person_roles = ["studio-member"]
    started = client.get("/auth/login", params={"next": "/"})
    client.get("/auth/callback", params=issuer.authorize(started.headers["location"]))
    answer = client.post("/api/v1/suggest", json={"question": QUESTION})
    assert answer.status_code == 403
    assert model.recording == []
    assert [row["result"] for row in _audit(rows)] == ["denied"]


def test_every_data_role_may_ask_and_the_rule_is_in_the_matrix() -> None:
    (rule,) = [r for r in authz.RULES if r.operation == "suggest_metric"]
    assert (rule.method, rule.path) == ("POST", "/api/v1/suggest")
    assert rule.roles == frozenset(authz.ROLES)


def test_the_gateway_refuses_a_bad_address_or_key() -> None:
    with pytest.raises(ValueError, match="address"):
        ModelGateway("ftp://litellm:4000/v1", MODEL_KEY)
    with pytest.raises(ValueError, match="key"):
        ModelGateway("http://litellm:4000/v1", "with space")
    with pytest.raises(ValueError, match="key"):
        ModelGateway("http://litellm:4000/v1", "")


def test_the_start_reads_the_key_from_its_file_and_runs_without_one(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    key_file = tmp_path / "data-model.key"
    assert load(None, key_file) is None
    assert load("http://litellm:4000/v1", key_file) is None
    key_file.write_text("  \n", encoding="ascii")
    assert load("http://litellm:4000/v1", key_file) is None
    key_file.write_text(MODEL_KEY + "\n", encoding="ascii")
    loaded = load("http://litellm:4000/v1", key_file)
    assert loaded is not None
    assert MODEL_KEY not in repr(loaded)
    assert MODEL_KEY not in caplog.text
