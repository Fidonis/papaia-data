"""Data as a task source of "Meine Aufgaben" (PLT-81, DAT-03; d&a 1.10, 1.16, RE-53, RE-71).

- `GET /api/v1/me/tasks` and `/summary` answer the calling person's own tasks
  in `papaia.task-item/1`: pending reviews for reviewers, metric requests for
  their recipients, and the notice of an answered request for the requester.
- Only `papaia-me`, `flow-console` and `papaia-studio-gateway` may read them;
  `flow-console` may read nothing else of Data (security 1.4, T19 (e)).
- A metric request ends when a recipient creates the metric with its
  `request_id` or refuses it with a reason: the project is open again at step 3,
  the new metric preselected, and the requester gets the notice.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from definitions_double import DATASET, METRIC, body
from fastapi.testclient import TestClient
from identity_double import (
    FLOW_CONSOLE,
    HOLDER,
    ME,
    PUBLIC,
    SERVICE_ACCOUNT,
    STUDIO,
    UI,
    FakeClock,
    FakeIssuer,
    wire,
)
from me_double import MemoryMeStore
from papaia_kit.audit import validate_event
from papaia_kit.catalog import ServicesReader
from papaia_kit.tasks import check_summary, check_task_list
from test_review import _example

from papaia_data.app import create_app
from papaia_data.approvals import FourEyes
from papaia_data.health import HealthMonitor

CORRELATION = "5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b"
AUTHOR = "1a2b3c4d-0000-4000-8000-000000000001"
REVIEWER = "1a2b3c4d-0000-4000-8000-000000000002"
ASKER = "1a2b3c4d-0000-4000-8000-000000000003"
OTHER = "1a2b3c4d-0000-4000-8000-000000000004"
ADMIN = "1a2b3c4d-0000-4000-8000-000000000005"
TASKS = "/api/v1/me/tasks"
SUMMARY = "/api/v1/me/tasks/summary"
PROJECT = "vorhaben-1"
REQUEST = f"/api/v1/projects/{PROJECT}/metric-request"


class Stack:
    def __init__(self, issuer: FakeIssuer, clock: FakeClock, catalog: Path | None) -> None:
        async def up() -> bool:
            return True

        self.rows: list[dict[str, Any]] = []
        four_eyes = FourEyes(ServicesReader(catalog).get if catalog else lambda: None)
        services = wire(
            HealthMonitor(database=up, identity=up, clock=clock),
            issuer,
            audit=self.rows.append,
            four_eyes=four_eyes,
        )
        assert isinstance(services.me, MemoryMeStore)
        self.me = services.me
        self.me.add_project(ASKER, PROJECT, "Wie hoch ist die Retourenquote?", "Retourenquote")
        self.client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
        self.issuer = issuer
        author = self.headers(AUTHOR, "data-author")
        dataset = {"id": "auftraege", **DATASET}
        assert self.client.post("/api/v1/datasets", json=dataset, headers=author).status_code == 201
        metric = {"id": "auftragswert", **METRIC}
        assert self.client.post("/api/v1/metrics", json=metric, headers=author).status_code == 201
        self.rows.clear()

    def headers(self, sub: str, *roles: str, azp: str = STUDIO) -> dict[str, str]:
        token = self.issuer.person_token(azp=azp, aud=HOLDER, sub=sub, roles=list(roles))
        return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}

    def tasks(self, sub: str, *roles: str, azp: str = ME) -> list[dict[str, Any]]:
        response = self.client.get(TASKS, headers=self.headers(sub, *roles, azp=azp))
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        document = response.json()
        check_task_list(document, source="data")
        items: list[dict[str, Any]] = document["tasks"]
        return items

    def summary(self, sub: str, *roles: str) -> dict[str, Any]:
        response = self.client.get(SUMMARY, headers=self.headers(sub, *roles, azp=ME))
        assert response.status_code == 200, response.text
        check_summary(response.json())
        found: dict[str, Any] = response.json()
        return found

    def ask(self, payload: dict[str, Any] | None = None, sub: str = ASKER) -> Any:
        return self.client.post(
            REQUEST,
            json=payload or {"dataset_id": "auftraege"},
            headers=self.headers(sub, "data-member"),
        )


type Catalog = Callable[[str], Path]


@pytest.fixture
def catalog(tmp_path: Path) -> Catalog:
    def write(four_eyes: str) -> Path:
        data = _example()
        data["security_profile"] = "standard"
        data["approvals"] = {"four_eyes": four_eyes}
        path = tmp_path / "services.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    return write


@pytest.fixture
def stack(issuer: FakeIssuer, clock: FakeClock) -> Stack:
    return Stack(issuer, clock, None)


def _kinds(items: list[dict[str, Any]]) -> list[str]:
    return [item["kind"] for item in items]


# --- pending reviews -------------------------------------------------------------


def test_a_pending_review_appears_for_the_reviewer_only(stack: Stack) -> None:
    (item,) = stack.tasks(REVIEWER, "data-reviewer")
    assert item["format"] == "papaia.task-item/1"
    assert (item["source"], item["kind"]) == ("data", "kpi_review")
    assert item["id"] == "data:review:metric:auftragswert:1"
    assert item["title"]["de"] == "Kennzahl prüfen: Auftragswert (Version 1)"
    assert item["title"]["en"] == "Review metric: Auftragswert (version 1)"
    assert item["href"] == "/reviews?metric=auftragswert&version=1"
    assert item["due_at"] is None
    assert item["ref"] == {"metric_id": "auftragswert", "version": 1}
    # Neither the author without the reviewer role nor anyone else sees it.
    assert stack.tasks(AUTHOR, "data-author") == []
    assert stack.tasks(OTHER, "data-member") == []
    assert stack.tasks(OTHER) == []


def test_four_eyes_on_keep_the_own_version_out_of_the_creators_list(stack: Stack) -> None:
    # No catalog counts as four eyes on: the creator cannot review the own version.
    assert stack.tasks(AUTHOR, "data-author", "data-reviewer") == []


def test_four_eyes_off_list_the_own_version_for_a_creator_with_the_reviewer_role(
    issuer: FakeIssuer, clock: FakeClock, catalog: Catalog
) -> None:
    stack = Stack(issuer, clock, catalog("off"))
    assert _kinds(stack.tasks(AUTHOR, "data-author", "data-reviewer")) == ["kpi_review"]


def test_a_reviewed_version_leaves_the_list(stack: Stack) -> None:
    review = "/api/v1/metrics/auftragswert/versions/1/review"
    headers = stack.headers(REVIEWER, "data-reviewer")
    answer = stack.client.post(review, json={"status": "geprueft"}, headers=headers)
    assert answer.status_code == 200, answer.text
    assert stack.tasks(REVIEWER, "data-reviewer") == []


def test_the_summary_counts_the_list_and_its_revision_follows_it(stack: Stack) -> None:
    before = stack.summary(REVIEWER, "data-reviewer")
    assert (before["open"], before["overdue"]) == (1, 0)
    again = stack.summary(REVIEWER, "data-reviewer")
    assert again["revision"] == before["revision"]
    review = "/api/v1/metrics/auftragswert/versions/1/review"
    headers = stack.headers(REVIEWER, "data-reviewer")
    assert (
        stack.client.post(review, json={"status": "geprueft"}, headers=headers).status_code == 200
    )
    after = stack.summary(REVIEWER, "data-reviewer")
    assert (after["open"], after["overdue"]) == (0, 0)
    assert after["revision"] != before["revision"]
    # Another person's list has its own revision.
    assert stack.summary(OTHER)["revision"] != before["revision"]


# --- callers ---------------------------------------------------------------------


@pytest.mark.parametrize("azp", [ME, FLOW_CONSOLE, STUDIO])
def test_the_three_task_callers_read_the_routes(stack: Stack, azp: str) -> None:
    assert _kinds(stack.tasks(REVIEWER, "data-reviewer", azp=azp)) == ["kpi_review"]
    headers = stack.headers(REVIEWER, "data-reviewer", azp=azp)
    assert stack.client.get(SUMMARY, headers=headers).status_code == 200


def test_another_released_client_gets_403_on_the_task_routes(stack: Stack) -> None:
    for path in (TASKS, SUMMARY):
        response = stack.client.get(
            path, headers=stack.headers(REVIEWER, "data-reviewer", azp=SERVICE_ACCOUNT)
        )
        # The service account is refused as no person, or as a caller without pairing.
        assert response.status_code in (401, 403)
    stack.rows.clear()


def test_the_session_of_datas_own_interface_does_not_read_the_task_routes(
    stack: Stack, issuer: FakeIssuer
) -> None:
    started = stack.client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    assert stack.client.get("/auth/callback", params=answer).status_code == 303
    assert stack.client.get(TASKS).status_code == 401


def test_a_console_token_on_another_route_answers_403(stack: Stack) -> None:
    headers = stack.headers(REVIEWER, *("data-member", "data-reviewer"), azp=FLOW_CONSOLE)
    for method, path in (
        ("GET", "/api/v1/datasets"),
        ("GET", "/api/v1/metrics/auftragswert"),
        ("GET", "/api/v1/me"),
        ("POST", "/api/v1/metrics/auftragswert/versions/1/review"),
    ):
        response = stack.client.request(method, path, headers=headers, json={"status": "geprueft"})
        assert response.status_code == 403, (path, response.text)
        # The module API answers in its contract's form (`forbidden`).
        assert response.json()["code"] in ("PK-ACCESS-001", "forbidden")
    assert [row["result"] for row in stack.rows] == ["denied"] * 4
    assert {row["azp"] for row in stack.rows} == {FLOW_CONSOLE}
    for row in stack.rows:
        validate_event({**row, "source_seq": 1})
    # Nothing changed by the refused review.
    assert _kinds(stack.tasks(REVIEWER, "data-reviewer")) == ["kpi_review"]


def test_the_personal_area_client_reads_no_route_outside_its_pairings(stack: Stack) -> None:
    headers = stack.headers(REVIEWER, "data-reviewer", azp=ME)
    assert stack.client.get("/api/v1/datasets", headers=headers).status_code == 403
    assert stack.client.get("/api/v1/me", headers=headers).status_code == 200


def test_a_request_that_names_another_person_is_refused(stack: Stack) -> None:
    headers = stack.headers(REVIEWER, "data-reviewer", azp=ME)
    response = stack.client.get(TASKS, params={"sub": OTHER}, headers=headers)
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"


# --- metric requests ------------------------------------------------------------


def test_a_metric_request_goes_to_the_responsible_person_of_the_dataset(stack: Stack) -> None:
    response = stack.ask()
    assert response.status_code == 201, response.text
    created = response.json()
    assert (created["state"], created["recipient"]) == ("offen", "dataset_responsible")
    (project,) = [p for owner, p in stack.me.projects_by_id.values() if owner == ASKER]
    assert project.state == "wartet_auf_kennzahl"
    (row,) = stack.rows
    validate_event({**row, "source_seq": 1})
    assert (row["operation"], row["result"]) == ("request_metric", "allowed")
    assert row["object_ref"] == {"type": "metric_request", "id": created["id"]}

    (item,) = stack.tasks(AUTHOR, "data-author")
    assert item["kind"] == "kpi_request"
    assert item["id"] == f"data:request:{created['id']}"
    assert item["title"]["de"] == "Kennzahl angefragt: Retourenquote"
    assert item["href"] == f"/projects/{PROJECT}"
    assert item["subject"] == "Aufträge"
    # The requester and anyone else see no task; an administrator is the fallback.
    assert stack.tasks(ASKER, "data-member") == []
    assert stack.tasks(OTHER, "data-author") == []
    assert _kinds(stack.tasks(ADMIN, "data-admin")) == ["kpi_request"]


def test_a_request_about_an_existing_metric_goes_to_its_responsible_person(
    stack: Stack,
) -> None:
    response = stack.ask({"dataset_id": "auftraege", "metric_id": "auftragswert"})
    assert response.status_code == 201, response.text
    assert response.json()["recipient"] == "metric_responsible"
    assert _kinds(stack.tasks(AUTHOR, "data-author")) == ["kpi_request"]
    assert stack.tasks(ADMIN, "data-admin") == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"dataset_id": "unbekannt"},
        {"dataset_id": "auftraege", "extra": 1},
        {"dataset_id": 7},
        {"dataset_id": "auftraege", "metric_id": "unbekannt"},
    ],
)
def test_an_invalid_request_is_refused_and_audited(stack: Stack, payload: dict[str, Any]) -> None:
    response = stack.client.post(REQUEST, json=payload, headers=stack.headers(ASKER, "data-member"))
    assert response.status_code == 422
    (row,) = stack.rows
    assert (row["result"], row["error_code"]) == ("error", "PK-INPUT-001")


def test_only_the_owner_requests_a_metric_for_a_project(stack: Stack) -> None:
    assert stack.ask(sub=OTHER).status_code == 404
    assert stack.tasks(AUTHOR, "data-author") == []


def test_a_project_has_one_open_request_at_a_time(stack: Stack) -> None:
    assert stack.ask().status_code == 201
    assert stack.ask().status_code == 409


def test_a_refused_request_closes_the_task_and_tells_the_requester(stack: Stack) -> None:
    request_id = stack.ask().json()["id"]
    stack.rows.clear()
    refuse = f"/api/v1/metric-requests/{request_id}/refuse"
    # Someone who is no recipient cannot see or end the request.
    other = stack.headers(OTHER, "data-author")
    assert stack.client.post(refuse, json={"reason": "Nein"}, headers=other).status_code == 404
    author = stack.headers(AUTHOR, "data-author")
    for bad in ({}, {"reason": ""}, {"reason": "a\nb"}, {"reason": "x" * 201}, {"reason": 1}):
        assert stack.client.post(refuse, json=bad, headers=author).status_code == 422
    stack.rows.clear()
    reason = "Die Retouren liegen nicht in dieser Quelle."
    response = stack.client.post(refuse, json={"reason": reason}, headers=author)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "abgelehnt"
    (row,) = stack.rows
    validate_event({**row, "source_seq": 1})
    assert (row["operation"], row["result"]) == ("refuse_metric_request", "allowed")
    assert reason not in json.dumps(row)
    assert stack.client.post(refuse, json={"reason": reason}, headers=author).status_code == 409

    assert stack.tasks(AUTHOR, "data-author") == []
    (notice,) = stack.tasks(ASKER, "data-member")
    assert notice["kind"] == "kpi_request_answered"
    assert notice["title"]["de"] == f"Die Kennzahl wird nicht angelegt: {reason}"
    assert notice["href"] == f"/projects/{PROJECT}"
    (project,) = [p for owner, p in stack.me.projects_by_id.values() if owner == ASKER]
    assert (project.state, project.step, project.preselected_metric) == (
        "offen",
        "kennzahl",
        None,
    )


def test_a_metric_created_for_the_request_closes_it_and_is_preselected(stack: Stack) -> None:
    request_id = stack.ask().json()["id"]
    author = stack.headers(AUTHOR, "data-author")
    metric = {
        "id": "retourenquote",
        "request_id": request_id,
        **body(METRIC, title="Retourenquote"),
    }
    response = stack.client.post("/api/v1/metrics", json=metric, headers=author)
    assert response.status_code == 201, response.text
    assert stack.tasks(AUTHOR, "data-author", "data-reviewer") == []
    (notice,) = stack.tasks(ASKER, "data-member")
    assert notice["kind"] == "kpi_request_answered"
    assert notice["title"]["de"] == "Kennzahl Retourenquote ist angelegt."
    assert notice["title"]["en"] == "Metric Retourenquote has been created."
    (project,) = [p for owner, p in stack.me.projects_by_id.values() if owner == ASKER]
    assert (project.state, project.step, project.preselected_metric) == (
        "offen",
        "kennzahl",
        "retourenquote",
    )
    # The new version waits for its review like any other.
    assert "kpi_review" in _kinds(stack.tasks(REVIEWER, "data-reviewer"))


def test_a_metric_cannot_close_a_request_it_does_not_answer(stack: Stack) -> None:
    request_id = stack.ask().json()["id"]
    author = stack.headers(AUTHOR, "data-author")
    other = stack.headers(OTHER, "data-author")
    metric = {"id": "retourenquote", "request_id": request_id, **METRIC}
    # Not a recipient: no metric, request still open.
    assert stack.client.post("/api/v1/metrics", json=metric, headers=other).status_code == 404
    assert _kinds(stack.tasks(AUTHOR, "data-author")) == ["kpi_request"]
    # Unknown or malformed request ids are invalid input.
    for bad in ("req-0000000000000000", "../x", 5):
        wrong = {**metric, "request_id": bad}
        assert stack.client.post("/api/v1/metrics", json=wrong, headers=author).status_code in (
            404,
            422,
        )
    assert _kinds(stack.tasks(AUTHOR, "data-author")) == ["kpi_request"]


def test_the_notice_leaves_the_list_once_the_project_moves_on(stack: Stack) -> None:
    request_id = stack.ask().json()["id"]
    author = stack.headers(AUTHOR, "data-author")
    refuse = f"/api/v1/metric-requests/{request_id}/refuse"
    assert stack.client.post(refuse, json={"reason": "Nein"}, headers=author).status_code == 200
    assert len(stack.tasks(ASKER, "data-member")) == 1
    stack.me.touch_project(PROJECT)
    assert stack.tasks(ASKER, "data-member") == []


def test_the_session_of_the_interface_requests_with_the_display_name(
    stack: Stack, issuer: FakeIssuer
) -> None:
    assert issuer.access_azp == UI
    started = stack.client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"], sub=ASKER)
    assert stack.client.get("/auth/callback", params=answer).status_code == 303
    response = stack.client.post(REQUEST, json={"dataset_id": "auftraege"})
    assert response.status_code == 201, response.text
    (item,) = stack.tasks(AUTHOR, "data-author")
    assert item["title"]["de"] == "Kennzahl angefragt: Retourenquote – von Anna Beispiel"
    assert item["title"]["en"] == "Metric requested: Retourenquote – by Anna Beispiel"
