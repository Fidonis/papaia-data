"""Review status of a metric version with four eyes (DAT-03; d&a 1.4, E-18, Ä-53).

`POST /api/v1/metrics/{id}/versions/{v}/review` sets the status of one
version. The four-eyes rule comes from the platform catalog the core writes
(`approvals.four_eyes`, always on in profile `kritis`); Data keeps no setting
of its own. Every attempt leaves one `papaia.audit/1` row that the kit's
schema accepts.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from definitions_double import DATASET, METRIC, MemoryStore, body
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from papaia_kit.audit import validate_event
from papaia_kit.catalog import ServicesReader

from papaia_data.app import create_app
from papaia_data.approvals import FourEyes
from papaia_data.health import HealthMonitor

CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
REVIEWER = "7d1e2f3a-4b5c-4d6e-8f70-1a2b3c4d5e6f"
REVIEW = "/api/v1/metrics/auftragswert/versions/{}/review"
SELF_TEXT = "Sie können Ihre eigene Version nicht prüfen. Es wurde nichts geändert."
SELF_HINT = "Bitten Sie eine zweite Person mit der Rolle Data-Prüfer um die Prüfung."

type Catalog = Callable[..., Path]


def _example() -> dict[str, Any]:
    raw = (
        resources.files("papaia_kit")
        .joinpath("_data/contract/examples/platform-services.example.json")
        .read_text(encoding="utf-8")
    )
    data: dict[str, Any] = json.loads(raw)
    return data


@pytest.fixture
def catalog(tmp_path: Path) -> Catalog:
    """Write the core's catalog with the given profile and four-eyes value."""

    def write(profile: str = "standard", four_eyes: str | None = "off") -> Path:
        data = _example()
        data["security_profile"] = profile
        if four_eyes is None:
            data.pop("approvals")
        else:
            data["approvals"] = {"four_eyes": four_eyes}
        path = tmp_path / "services.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    return write


class Person:
    """Calls as one person with a Studio token of the given roles."""

    def __init__(self, client: TestClient, issuer: FakeIssuer, sub: str, roles: list[str]) -> None:
        self.client, self.issuer, self.sub, self.roles = client, issuer, sub, roles

    def headers(self) -> dict[str, str]:
        token = self.issuer.person_token(azp=STUDIO, aud=HOLDER, roles=self.roles, sub=self.sub)
        return {"Authorization": f"Bearer {token}", "X-Papaia-Correlation-Id": CORRELATION}

    def get(self, path: str) -> Any:
        return self.client.get(path, headers=self.headers())

    def post(self, path: str, payload: object) -> Any:
        return self.client.post(path, json=payload, headers=self.headers())


class Stack:
    """The service wired against the doubles, with one catalog file."""

    def __init__(self, issuer: FakeIssuer, clock: FakeClock, catalog: Path | None) -> None:
        async def up() -> bool:
            return True

        self.rows: list[dict[str, Any]] = []
        self.store = MemoryStore()
        four_eyes = FourEyes(ServicesReader(catalog).get if catalog else lambda: None)
        services = wire(
            HealthMonitor(database=up, identity=up, clock=clock),
            issuer,
            audit=self.rows.append,
            store=self.store,
            four_eyes=four_eyes,
        )
        self.client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
        self.issuer = issuer

    def person(self, sub: str, *roles: str) -> Person:
        return Person(self.client, self.issuer, sub, list(roles))

    def lead(self, author: Person) -> None:
        """Author creates dataset and metric (version 1, draft); the rows are dropped."""
        assert author.post("/api/v1/datasets", {"id": "auftraege", **DATASET}).status_code == 201
        assert author.post("/api/v1/metrics", {"id": "auftragswert", **METRIC}).status_code == 201
        self.rows.clear()

    def status(self, version: int = 1) -> str:
        reader = self.person("carla", "data-member")
        found = reader.get(f"/api/v1/metrics/auftragswert/versions/{version}").json()
        return str(found["status"])


@pytest.fixture
def stack(issuer: FakeIssuer, clock: FakeClock) -> Callable[[Path | None], Stack]:
    return lambda path: Stack(issuer, clock, path)


def _row(stack: Stack) -> dict[str, Any]:
    (row,) = stack.rows
    # The kit's outbox writer assigns `source_seq` when it stores the row.
    validate_event({**row, "source_seq": 1})
    assert (row["operation"], row["effect"], row["correlation_id"]) == (
        "review_metric",
        "write",
        CORRELATION,
    )
    return row


# --- DAT-03-A1 (Ä-53): four eyes on ---------------------------------------------------


@pytest.mark.parametrize(
    ("profile", "four_eyes"),
    [("standard", "on"), ("kritis", "on"), ("kritis", "off")],
    ids=["standard-on", "kritis", "kritis-with-off"],
)
def test_own_review_is_refused_while_four_eyes_are_on(
    stack: Callable[[Path | None], Stack], catalog: Catalog, profile: str, four_eyes: str
) -> None:
    # A kritis catalog with "off" fails the kit schema: no valid catalog, so four eyes stay on.
    path = catalog(profile, four_eyes)
    s = stack(path)
    dana = s.person(PERSON, "data-author", "data-reviewer")
    s.lead(dana)

    response = dana.post(REVIEW.format(1), {"status": "geprueft"})

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert (problem["code"], problem["class"]) == ("DATA-REVIEW-SELF", "forbidden_or_not_found")
    assert (problem["message"], problem["hint"]) == (SELF_TEXT, SELF_HINT)
    assert s.status() == "entwurf"
    row = _row(s)
    assert (row["result"], row["error_code"], row["sub"]) == ("denied", "DATA-REVIEW-SELF", PERSON)
    assert row["object_ref"] == {"type": "metric", "id": "auftragswert@1"}
    assert "selbstfreigabe" not in (row.get("detail") or {})


def test_without_a_catalog_four_eyes_are_on(stack: Callable[[Path | None], Stack]) -> None:
    s = stack(None)
    dana = s.person(PERSON, "data-author", "data-reviewer")
    s.lead(dana)
    assert dana.post(REVIEW.format(1), {"status": "geprueft"}).status_code == 403
    assert s.status() == "entwurf"


# --- DAT-03-A2: a second person reviews ---------------------------------------------------


@pytest.mark.parametrize("four_eyes", ["on", "off"])
def test_a_second_reviewer_sets_reviewed_with_person_and_time(
    stack: Callable[[Path | None], Stack], catalog: Catalog, four_eyes: str
) -> None:
    s = stack(catalog("standard", four_eyes))
    dana = s.person(PERSON, "data-author", "data-reviewer")
    rolf = s.person(REVIEWER, "data-reviewer")
    s.lead(dana)

    response = rolf.post(REVIEW.format(1), {"status": "geprueft"})

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    version = response.json()
    assert (version["status"], version["reviewed_by"], version["self_reviewed"]) == (
        "geprueft",
        REVIEWER,
        False,
    )
    assert version["reviewed_at"].endswith("Z")
    assert s.status() == "geprueft"
    row = _row(s)
    assert (row["result"], row["sub"], row["data_class"]) == ("allowed", REVIEWER, "internal")
    assert row["object_ref"] == {"type": "metric", "id": "auftragswert@1"}
    assert "selbstfreigabe" not in (row.get("detail") or {})
    assert "Auftragswert" not in json.dumps(s.rows)


# --- DAT-03-A6 (Ä-53): four eyes off --------------------------------------------------------


@pytest.mark.parametrize("four_eyes", ["off", None], ids=["off", "default"])
def test_own_review_with_four_eyes_off_is_flagged(
    stack: Callable[[Path | None], Stack], catalog: Catalog, four_eyes: str | None
) -> None:
    s = stack(catalog("standard", four_eyes))
    dana = s.person(PERSON, "data-author", "data-reviewer")
    s.lead(dana)

    response = dana.post(REVIEW.format(1), {"status": "geprueft"})

    assert response.status_code == 200
    version = response.json()
    assert (version["status"], version["reviewed_by"], version["self_reviewed"]) == (
        "geprueft",
        PERSON,
        True,
    )
    read = s.person("carla", "data-member").get("/api/v1/metrics/auftragswert/versions/1").json()
    assert read["self_reviewed"] is True
    row = _row(s)
    assert (row["result"], row["sub"]) == ("allowed", PERSON)
    assert row["detail"] == {"selbstfreigabe": True}


# --- DAT-03-A3: a new version starts as a draft ---------------------------------------------


def test_a_new_version_is_a_draft_and_the_reviewed_one_stays(
    stack: Callable[[Path | None], Stack], catalog: Catalog
) -> None:
    s = stack(catalog("standard", "on"))
    dana = s.person(PERSON, "data-author", "data-reviewer")
    s.lead(dana)
    reviewed = s.person(REVIEWER, "data-reviewer").post(REVIEW.format(1), {"status": "geprueft"})
    assert reviewed.status_code == 200

    changed = body(METRIC, description="Summe der Auftragswerte netto")
    created = dana.post("/api/v1/metrics/auftragswert/versions", {"base_version": 1, **changed})

    assert created.status_code == 201
    assert (created.json()["version"], created.json()["status"]) == (2, "entwurf")
    assert created.json()["reviewed_by"] is None
    assert (s.status(1), s.status(2)) == ("geprueft", "entwurf")


# --- DAT-03-A5: outdated -------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["reviewer", "responsible"])
def test_a_reviewer_or_the_responsible_person_sets_outdated(
    stack: Callable[[Path | None], Stack], catalog: Catalog, who: str
) -> None:
    s = stack(catalog("standard", "on"))
    dana = s.person(PERSON, "data-author")
    rolf = s.person(REVIEWER, "data-reviewer")
    s.lead(dana)
    assert rolf.post(REVIEW.format(1), {"status": "geprueft"}).status_code == 200
    s.rows.clear()
    # The responsible person is the author and holds no reviewer role.
    acting = rolf if who == "reviewer" else dana

    response = acting.post(REVIEW.format(1), {"status": "veraltet"})

    assert response.status_code == 200
    version = response.json()
    # The review stays on record; the status is visible to every Data role.
    assert (version["status"], version["reviewed_by"]) == ("veraltet", REVIEWER)
    assert s.status() == "veraltet"
    row = _row(s)
    assert (row["result"], row["sub"]) == ("allowed", acting.sub)
    assert "selbstfreigabe" not in (row.get("detail") or {})


def test_another_author_may_not_set_outdated(
    stack: Callable[[Path | None], Stack], catalog: Catalog
) -> None:
    s = stack(catalog("standard", "on"))
    dana = s.person(PERSON, "data-author")
    s.lead(dana)
    s.person(REVIEWER, "data-reviewer").post(REVIEW.format(1), {"status": "geprueft"})
    s.rows.clear()

    response = s.person("bea", "data-author").post(REVIEW.format(1), {"status": "veraltet"})

    assert response.status_code == 403
    assert response.json()["code"] == "PK-ACCESS-001"
    assert s.status() == "geprueft"
    row = _row(s)
    assert (row["result"], row["error_code"]) == ("denied", "PK-ACCESS-001")


# --- rights, transitions and input ------------------------------------------------------------


def test_only_a_reviewer_sets_reviewed(
    stack: Callable[[Path | None], Stack], catalog: Catalog
) -> None:
    s = stack(catalog("standard", "off"))
    dana = s.person(PERSON, "data-author")
    s.lead(dana)
    # Author without the reviewer role, also with four eyes off: refused.
    assert dana.post(REVIEW.format(1), {"status": "geprueft"}).status_code == 403
    admin = s.person("doris", "data-admin").post(REVIEW.format(1), {"status": "geprueft"})
    assert (admin.status_code, admin.json()["code"]) == (403, "PK-ACCESS-001")
    # A member does not pass the rights check of the route at all.
    member = s.person("carla", "data-member").post(REVIEW.format(1), {"status": "geprueft"})
    assert member.status_code == 403
    assert s.status() == "entwurf"
    assert [r["result"] for r in s.rows] == ["denied", "denied", "denied"]


def test_only_an_administrator_withdraws(
    stack: Callable[[Path | None], Stack], catalog: Catalog
) -> None:
    s = stack(catalog("standard", "on"))
    dana = s.person(PERSON, "data-author", "data-reviewer")
    s.lead(dana)
    assert dana.post(REVIEW.format(1), {"status": "zurueckgezogen"}).status_code == 403
    response = s.person("doris", "data-admin").post(REVIEW.format(1), {"status": "zurueckgezogen"})
    assert response.status_code == 200
    assert (response.json()["status"], response.json()["reviewed_by"]) == ("zurueckgezogen", None)
    again = s.person("doris", "data-admin").post(REVIEW.format(1), {"status": "zurueckgezogen"})
    assert (again.status_code, again.json()["code"]) == (409, "PK-CONFLICT-001")


@pytest.mark.parametrize(
    ("first", "then"),
    [(None, "veraltet"), ("geprueft", "geprueft")],
    ids=["draft-to-outdated", "reviewed-twice"],
)
def test_a_transition_that_does_not_fit_the_status_is_a_conflict(
    stack: Callable[[Path | None], Stack], catalog: Catalog, first: str | None, then: str
) -> None:
    s = stack(catalog("standard", "on"))
    s.lead(s.person(PERSON, "data-author"))
    rolf = s.person(REVIEWER, "data-reviewer")
    if first:
        assert rolf.post(REVIEW.format(1), {"status": first}).status_code == 200
    before = s.status()
    s.rows.clear()

    response = rolf.post(REVIEW.format(1), {"status": then})

    assert (response.status_code, response.json()["code"]) == (409, "PK-CONFLICT-001")
    assert s.status() == before
    assert _row(s)["result"] == "error"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"status": "entwurf"},
        {"status": "GEPRUEFT"},
        {"status": 1},
        {"status": "geprueft", "reviewed_by": "someone"},
        ["geprueft"],
    ],
)
def test_an_invalid_body_is_refused_and_changes_nothing(
    stack: Callable[[Path | None], Stack], catalog: Catalog, payload: object
) -> None:
    s = stack(catalog("standard", "off"))
    s.lead(s.person(PERSON, "data-author"))
    response = s.person(REVIEWER, "data-reviewer").post(REVIEW.format(1), payload)
    assert (response.status_code, response.json()["code"]) == (422, "PK-INPUT-001")
    assert s.status() == "entwurf"
    assert _row(s)["result"] == "error"


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/api/v1/metrics/auftragswert/versions/2/review", 404),
        ("/api/v1/metrics/fehlt/versions/1/review", 404),
        ("/api/v1/metrics/Bad_Id/versions/1/review", 422),
        ("/api/v1/metrics/auftragswert/versions/0/review", 422),
        ("/api/v1/metrics/auftragswert/versions/1/review?x=1", 422),
    ],
)
def test_unknown_or_malformed_targets_are_refused(
    stack: Callable[[Path | None], Stack], catalog: Catalog, path: str, status: int
) -> None:
    s = stack(catalog("standard", "off"))
    s.lead(s.person(PERSON, "data-author"))
    response = s.person(REVIEWER, "data-reviewer").post(path, {"status": "geprueft"})
    assert response.status_code == status
    assert _row(s)["result"] == "error"
    assert s.status() == "entwurf"
