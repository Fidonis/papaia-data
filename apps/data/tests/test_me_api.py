"""Module API of Data for the personal area, contract version 2 (DAT-37, PLT-57; F-D16, D-08).

The API acts for the person of the token only: summary, export of the
person's own data, deletion of the person's projects with their question
texts (receipt, erasure journal) and the one settings group of Data. It is
called by the personal area with an exchanged person token for the audience
`papaia-data`; Data's own session and service accounts are refused.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from definitions_double import ANALYSIS, DATASET, METRIC, MemoryStore, body
from fastapi.testclient import TestClient
from identity_double import (
    HOLDER,
    ME,
    PERSON,
    PUBLIC,
    SERVICE_ACCOUNT,
    STUDIO,
    FakeClock,
    FakeIssuer,
    wire,
)
from me_double import MemoryMeStore, seed_projects
from papaia_kit.conformance.me_v2 import MeTarget, run_me_v2_suite
from papaia_kit.erasure import ErasureJournal, ErasureKey, read_journal

from papaia_data.app import Services, create_app
from papaia_data.definitions.model import Ref
from papaia_data.definitions.store import NewVersion
from papaia_data.health import HealthMonitor
from papaia_data.me.declaration import DECLARATION
from papaia_data.me.journal import JOURNAL_MODULE, KitJournal

OTHER = "7d1e2f3a-4b5c-4d6e-8f70-819203a4b5c6"
CORRELATION = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
BASE = "/api/v1/me"
ERASE = f"{BASE}/data/projects/erase"
QUESTION = "Wie hoch war der Auftragswert je Region im letzten Quartal?"


class RecordingJournal:
    """Erasure journal double: keeps the entries as the kit writer would get them."""

    def __init__(self, *, fail: bool = False) -> None:
        self.entries: list[tuple[str, str, str]] = []
        self.fail = fail

    def record_erase(self, object_ref: str, sub: str, correlation_id: str) -> int:
        if self.fail:
            raise OSError("journal not writable")
        self.entries.append((object_ref, sub, correlation_id))
        return len(self.entries)


@dataclass
class Stack:
    client: TestClient
    issuer: FakeIssuer
    clock: FakeClock
    me: MemoryMeStore
    rows: list[dict[str, Any]] = field(default_factory=list)

    def token(self, sub: str = PERSON, **changes: Any) -> str:
        options: dict[str, Any] = {"azp": ME, "aud": HOLDER, "sub": sub, **changes}
        return self.issuer.person_token(**options)

    def headers(self, sub: str = PERSON, **changes: Any) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token(sub, **changes)}",
            "X-Papaia-Correlation-Id": CORRELATION,
        }


def _definitions() -> MemoryStore:
    """PERSON's dataset and metric (both in use), PERSON's analysis (unused), OTHER's dataset."""
    store = MemoryStore()

    async def seed() -> None:
        await store.create("dataset", "auftraege", NewVersion(body(DATASET), "internal", PERSON))
        await store.create(
            "metric",
            "auftragswert",
            NewVersion(body(METRIC), "internal", PERSON, (Ref("auftraege", 1),)),
        )
        await store.create(
            "analysis",
            "nach-region",
            NewVersion(body(ANALYSIS), "internal", PERSON, (Ref("auftragswert", 1),)),
        )
        await store.create("dataset", "lager", NewVersion(body(DATASET), "internal", OTHER))

    asyncio.run(seed())
    return store


def _stack(issuer: FakeIssuer, clock: FakeClock, journal: Any = None) -> Stack:
    async def up() -> bool:
        return True

    rows: list[dict[str, Any]] = []
    services: Services = wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        audit=rows.append,
        store=_definitions(),
        journal=journal,
    )
    assert isinstance(services.me, MemoryMeStore)
    seed_projects(services.me, PERSON, [QUESTION, "Welche Kunden bestellen am häufigsten?"])
    seed_projects(services.me, OTHER, ["Wie viele Retouren gab es?"])
    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    return Stack(client, issuer, clock, services.me, rows)


@pytest.fixture
def journal() -> RecordingJournal:
    return RecordingJournal()


@pytest.fixture
def stack(issuer: FakeIssuer, clock: FakeClock, journal: RecordingJournal) -> Stack:
    return _stack(issuer, clock, journal)


def _key() -> str:
    return str(uuid.uuid4())


def _erase(stack: Stack, key: str | None = None, **changes: Any) -> Any:
    headers = stack.headers(**changes)
    headers["Idempotency-Key"] = key or _key()
    return stack.client.post(ERASE, json={}, headers=headers)


def _problem(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.headers["cache-control"] == "no-store"
    answer: dict[str, Any] = response.json()
    assert (answer["status"], answer["code"]) == (status, code)
    return answer


# --- the kit suite me-v2 (ME-19, V-09) ----------------------------------------


@dataclass(frozen=True)
class _Reply:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except ValueError:
            return None

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").partition(";")[0].strip().lower()


class _InProcessHttp:
    """The suite's HTTP transport, answered by the application in process."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def send(
        self,
        method: str,
        url: str,
        body: bytes | None,
        headers: dict[str, str],
        timeout: float,  # noqa: ARG002 - same signature as the kit's transport
    ) -> _Reply:
        response = self.client.request(method, url, content=body, headers=headers)
        lowered = {k.lower(): v for k, v in response.headers.items()}
        return _Reply(response.status_code, lowered, response.content)


class _KitTokens:
    """Person tokens of the identity double, as the kit's test issuer hands them out."""

    def __init__(self, issuer: FakeIssuer) -> None:
        self.issuer = issuer

    def token(
        self, *, sub: str, azp: str, aud: str | list[str], roles: Any, auth_age: int = 0
    ) -> str:
        return self.issuer.person_token(sub=sub, azp=azp, aud=aud, roles=roles, auth_age=auth_age)


def test_the_kit_suite_me_v2_passes(stack: Stack) -> None:
    stack.me.add_project("kit-conformance-person", "kit-1", QUESTION)
    target = MeTarget(
        url=f"{PUBLIC}{BASE}",
        declaration=DECLARATION,
        tokens=_KitTokens(stack.issuer),
        audience=HOLDER,
    )
    result = run_me_v2_suite(target, http=_InProcessHttp(stack.client))  # type: ignore[arg-type]
    failed = {c.name: c.failures for c in result.cases if not c.ok}
    assert failed == {}
    # Every check ran: the export needs a fresh sign-in, the projects have a receipt.
    assert result.properties == ()


# --- read and settings ---------------------------------------------------------


def test_read_answers_the_settings_group_with_its_default(stack: Stack) -> None:
    response = stack.client.get(BASE, headers=stack.headers())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "contract": 2,
        "module": "papaia-data",
        "groups": {"console": {"etag": '"console-0"', "values": {"start_page": "projects"}}},
    }


def test_replace_stores_the_value_and_audits_the_write(stack: Stack) -> None:
    headers = {**stack.headers(), "If-Match": '"console-0"', "Idempotency-Key": _key()}
    response = stack.client.put(f"{BASE}/console", json={"start_page": "catalog"}, headers=headers)
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["values"] == {"start_page": "catalog"}
    assert answer["etag"] == response.headers["etag"] == '"console-1"'
    assert stack.client.get(BASE, headers=stack.headers()).json()["groups"]["console"] == {
        "etag": '"console-1"',
        "values": {"start_page": "catalog"},
    }
    (row,) = stack.rows
    assert (row["result"], row["operation"], row["catalog_id"]) == (
        "allowed",
        "me_replace_settings",
        "data.me",
    )
    assert row["correlation_id"] == CORRELATION
    assert row["object_ref"] == {"type": "me_settings", "id": "console"}
    assert '"catalog"' not in json.dumps(row)


@pytest.mark.parametrize(
    ("sent", "pointer", "code"),
    [
        ({"start_page": "everything"}, "/start_page", "not_an_option"),
        ({"start_page": 1}, "/start_page", "wrong_type"),
        ({}, "/start_page", "required"),
        ({"start_page": "projects", "colour": "red"}, "/colour", "unknown_key"),
    ],
    ids=["unknown-option", "wrong-type", "missing", "undeclared"],
)
def test_invalid_values_are_field_errors(
    stack: Stack, sent: dict[str, Any], pointer: str, code: str
) -> None:
    headers = {**stack.headers(), "If-Match": '"console-0"', "Idempotency-Key": _key()}
    response = stack.client.put(f"{BASE}/console", json=sent, headers=headers)
    answer = _problem(response, 422, "invalid")
    assert {"pointer": pointer, "code": code} in answer["errors"]
    assert stack.me.groups == {}


def test_an_unknown_group_is_named(stack: Stack) -> None:
    headers = {**stack.headers(), "If-Match": '"x-0"', "Idempotency-Key": _key()}
    response = stack.client.put(f"{BASE}/memory", json={}, headers=headers)
    _problem(response, 404, "unknown_group")


@pytest.mark.parametrize(
    "content",
    [b"not json", b"[]", b'{"start_page": NaN}', b'{"a": 1, "a": 2}'],
    ids=["text", "array", "nan", "duplicate-key"],
)
def test_a_body_that_is_not_a_json_object_is_malformed(stack: Stack, content: bytes) -> None:
    headers = {
        **stack.headers(),
        "If-Match": '"console-0"',
        "Idempotency-Key": _key(),
        "Content-Type": "application/json",
    }
    response = stack.client.put(f"{BASE}/console", content=content, headers=headers)
    _problem(response, 400, "malformed_request")


@pytest.mark.parametrize("value", ["*", 'W/"console-0"', "console-0", '"' + "a" * 200 + '"'])
def test_if_match_accepts_one_strong_etag_only(stack: Stack, value: str) -> None:
    headers = {**stack.headers(), "If-Match": value, "Idempotency-Key": _key()}
    response = stack.client.put(f"{BASE}/console", json={"start_page": "catalog"}, headers=headers)
    answer = _problem(response, 412, "stale")
    assert answer["etag"] == '"console-0"'


@pytest.mark.parametrize("value", ["not-a-uuid", "", '"' + "0" * 36 + '"'])
def test_a_malformed_idempotency_key_is_refused(stack: Stack, value: str) -> None:
    headers = {**stack.headers(), "If-Match": '"console-0"', "Idempotency-Key": value}
    response = stack.client.put(f"{BASE}/console", json={"start_page": "catalog"}, headers=headers)
    _problem(response, 400, "malformed_request")


def test_the_idempotency_key_also_takes_the_structured_field_form(stack: Stack) -> None:
    key = _key()
    first = {**stack.headers(), "If-Match": '"console-0"', "Idempotency-Key": f'"{key}"'}
    again = {**stack.headers(), "If-Match": '"console-0"', "Idempotency-Key": key}
    sent = {"start_page": "catalog"}
    one = stack.client.put(f"{BASE}/console", json=sent, headers=first)
    two = stack.client.put(f"{BASE}/console", json=sent, headers=again)
    assert one.status_code == two.status_code == 200
    assert one.json() == two.json()


def test_idempotency_keys_belong_to_one_person(stack: Stack) -> None:
    key, sent = _key(), {"start_page": "catalog"}
    for sub in (PERSON, OTHER):
        headers = {**stack.headers(sub), "If-Match": '"console-0"', "Idempotency-Key": key}
        response = stack.client.put(f"{BASE}/console", json=sent, headers=headers)
        assert response.status_code == 200
        assert response.json()["etag"] == '"console-1"'


# --- summary (DAT-37-A1, PLT-57-A1) --------------------------------------------


def test_summary_counts_projects_and_own_definitions_without_content(stack: Stack) -> None:
    response = stack.client.get(f"{BASE}/data/summary", headers=stack.headers())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    answer = response.json()
    assert answer["contract"] == 2
    counts = {c["id"]: c["count"] for c in answer["categories"]}
    # Own: dataset and metric are in use, the analysis is not; OTHER's dataset is not counted.
    assert counts == {"projects": 2, "definitions": 1, "used_definitions": 2}
    used = next(c for c in answer["categories"] if c["id"] == "used_definitions")
    assert used["retention"]["de"] == "Nicht löschbar, weil verwendet."
    assert QUESTION not in response.text
    assert "auftraege" not in response.text


def test_the_summary_of_another_person_counts_only_theirs(stack: Stack) -> None:
    answer = stack.client.get(f"{BASE}/data/summary", headers=stack.headers(OTHER)).json()
    counts = {c["id"]: c["count"] for c in answer["categories"]}
    assert counts == {"projects": 1, "definitions": 1, "used_definitions": 0}


# --- export (DAT-37-A1, PLT-57-A2) ---------------------------------------------


def test_export_holds_own_projects_with_questions_and_own_definitions(stack: Stack) -> None:
    response = stack.client.get(f"{BASE}/data/export", headers=stack.headers())
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    export = response.json()
    assert export["format"] == "papaia-data.me-export/1"
    assert export["module"] == "papaia-data"
    assert [p["question_text"] for p in export["projects"]] == [
        QUESTION,
        "Welche Kunden bestellen am häufigsten?",
    ]
    assert {(d["kind"], d["id"], d["used"]) for d in export["definitions"]} == {
        ("dataset", "auftraege", True),
        ("metric", "auftragswert", True),
        ("analysis", "nach-region", False),
    }
    assert export["settings"] == {"console": {"start_page": "projects"}}
    assert "Retouren" not in response.text and "lager" not in response.text


def test_export_needs_a_fresh_sign_in(stack: Stack) -> None:
    response = stack.client.get(f"{BASE}/data/export", headers=stack.headers(auth_age=301))
    answer = _problem(response, 403, "step_up_required")
    assert answer["max_age"] == 300


def test_export_without_sign_in_time_needs_a_fresh_sign_in(stack: Stack) -> None:
    claims = stack.issuer.claims(stack.token())
    del claims["auth_time"]
    headers = {"Authorization": f"Bearer {stack.issuer.sign(claims)}"}
    response = stack.client.get(f"{BASE}/data/export", headers=headers)
    _problem(response, 403, "step_up_required")


# --- deletion with receipt and erasure journal (DAT-37-A2) ---------------------


def test_erase_removes_own_projects_and_their_questions(
    stack: Stack, journal: RecordingJournal
) -> None:
    response = _erase(stack)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    receipt = response.json()
    assert receipt["mode"] == "self"
    assert receipt["state"] == "done"
    assert receipt["deleted"] == 2
    assert receipt["receipt_id"] and receipt["operation_id"]
    # Projects and question texts gone; OTHER's project stays.
    assert [p.question_text for _, p in stack.me.projects_by_id.values()] == [
        "Wie viele Retouren gab es?"
    ]
    export = stack.client.get(f"{BASE}/data/export", headers=stack.headers()).json()
    assert export["projects"] == []
    assert QUESTION not in json.dumps(export)
    # Definitions in use stay and are reported as not deletable.
    summary = stack.client.get(f"{BASE}/data/summary", headers=stack.headers()).json()
    counts = {c["id"]: c["count"] for c in summary["categories"]}
    assert counts == {"projects": 0, "definitions": 1, "used_definitions": 2}
    # One journal entry per project, references only.
    assert sorted(ref for ref, _, _ in journal.entries) == sorted(
        f"project:{pid}" for pid in ("0b9c6f1e-1", "0b9c6f1e-2")
    )
    assert {(sub, cid) for _, sub, cid in journal.entries} == {(PERSON, CORRELATION)}
    assert stack.me.applied_seq == 2


def test_erase_writes_one_audit_row_without_content(stack: Stack) -> None:
    receipt = _erase(stack).json()
    (row,) = stack.rows
    assert (row["result"], row["operation"], row["effect"]) == (
        "allowed",
        "me_erase_projects",
        "delete",
    )
    assert row["correlation_id"] == CORRELATION
    assert row["object_ref"] == {"type": "me_category", "id": "projects"}
    assert row["detail"] == {"count": 2}
    assert receipt["receipt_id"] not in json.dumps(row)
    assert QUESTION not in json.dumps(row)


def test_the_repeat_of_an_erase_answers_the_same_receipt(
    stack: Stack, journal: RecordingJournal
) -> None:
    key = _key()
    first = _erase(stack, key)
    stack.me.add_project(PERSON, "neu", "Neue Frage")
    again = _erase(stack, key)
    assert again.status_code == first.status_code == 200
    assert again.json() == first.json()
    # Nothing was done a second time.
    assert len(journal.entries) == 2
    assert "neu" in stack.me.projects_by_id


def test_the_same_key_on_another_route_is_another_request(stack: Stack) -> None:
    key = _key()
    assert _erase(stack, key).status_code == 200
    headers = {**stack.headers(), "If-Match": '"console-0"', "Idempotency-Key": key}
    response = stack.client.put(f"{BASE}/console", json={"start_page": "catalog"}, headers=headers)
    assert response.status_code == 200


def test_erase_needs_a_fresh_sign_in(stack: Stack, journal: RecordingJournal) -> None:
    response = _erase(stack, auth_age=301)
    answer = _problem(response, 403, "step_up_required")
    assert answer["max_age"] == 300
    assert journal.entries == []
    assert len(stack.me.projects_by_id) == 3


def test_erase_needs_an_idempotency_key(stack: Stack) -> None:
    response = stack.client.post(ERASE, json={}, headers=stack.headers())
    _problem(response, 400, "malformed_request")
    assert len(stack.me.projects_by_id) == 3


def test_erase_takes_an_empty_body_only(stack: Stack) -> None:
    headers = {**stack.headers(), "Idempotency-Key": _key()}
    response = stack.client.post(ERASE, json={"kind": "erasure"}, headers=headers)
    _problem(response, 400, "malformed_request")
    assert len(stack.me.projects_by_id) == 3


def test_without_a_writable_journal_nothing_is_deleted(
    issuer: FakeIssuer, clock: FakeClock
) -> None:
    stack = _stack(issuer, clock, RecordingJournal(fail=True))
    response = _erase(stack)
    _problem(response, 503, "maintenance")
    assert len(stack.me.projects_by_id) == 3
    (row,) = stack.rows
    assert (row["result"], row["error_code"]) == ("error", "maintenance")


def test_standalone_without_a_journal_deletes(issuer: FakeIssuer, clock: FakeClock) -> None:
    stack = _stack(issuer, clock, None)
    assert _erase(stack).json()["deleted"] == 2
    assert stack.me.applied_seq == 0


def test_the_kit_journal_holds_references_only(tmp_path: Path) -> None:
    target, local = tmp_path / "target", tmp_path / "local"
    target.mkdir()
    local.mkdir()
    rows: list[dict[str, Any]] = []
    writer = ErasureJournal(
        JOURNAL_MODULE,
        key=ErasureKey(bytes(range(32))),
        target_dir=target,
        local_dir=local,
        audit=rows.append,
        writer="papaia-data",
    )
    seq = KitJournal(writer).record_erase("project:0b9c6f1e-1", PERSON, CORRELATION)
    (entry,) = read_journal(JOURNAL_MODULE, [target])
    assert (entry.seq, entry.kind.value, entry.object_ref, entry.reason) == (
        seq,
        "erase",
        "project:0b9c6f1e-1",
        "user_request",
    )
    raw = (target / f"{JOURNAL_MODULE}.jsonl").read_text()
    assert PERSON not in raw
    assert all(PERSON not in json.dumps(row) for row in rows)


# --- rights (DAT-37-A3, PLT-57-A3) ---------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda s, h: s.client.get(BASE, params={"sub": PERSON}, headers=h),
        lambda s, h: s.client.get(f"{BASE}/data/summary", params={"sub": PERSON}, headers=h),
        lambda s, h: s.client.get(f"{BASE}/data/export", params={"sub": PERSON}, headers=h),
        lambda s, h: s.client.post(
            ERASE, params={"sub": PERSON}, json={}, headers={**h, "Idempotency-Key": _key()}
        ),
    ],
    ids=["read", "summary", "export", "erase"],
)
def test_another_person_gets_403_for_a_persons_data(
    stack: Stack, call: Callable[[Stack, dict[str, str]], Any]
) -> None:
    response = call(stack, stack.headers(OTHER))
    _problem(response, 403, "forbidden")
    assert len(stack.me.projects_by_id) == 3
    (row,) = stack.rows
    assert (row["result"], row["sub"], row["error_code"]) == ("denied", OTHER, "forbidden")


def test_naming_oneself_is_allowed(stack: Stack) -> None:
    response = stack.client.get(
        f"{BASE}/data/summary", params={"sub": PERSON}, headers=stack.headers()
    )
    assert response.status_code == 200


def test_other_query_parameters_are_malformed(stack: Stack) -> None:
    response = stack.client.get(BASE, params={"group": "console"}, headers=stack.headers())
    _problem(response, 400, "malformed_request")


ROUTES: list[tuple[str, str]] = [
    ("GET", BASE),
    ("PUT", f"{BASE}/console"),
    ("GET", f"{BASE}/data/summary"),
    ("GET", f"{BASE}/data/export"),
    ("POST", ERASE),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_without_a_token_every_route_answers_401(stack: Stack, method: str, path: str) -> None:
    response = stack.client.request(method, path, headers={"X-Papaia-Correlation-Id": CORRELATION})
    _problem(response, 401, "unauthorized")
    (row,) = stack.rows
    assert (row["result"], row["catalog_id"]) == ("denied", "data.me")


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_a_token_for_another_audience_is_refused(stack: Stack, method: str, path: str) -> None:
    headers = stack.headers(aud="papaia-studio-me")
    _problem(stack.client.request(method, path, headers=headers), 401, "unauthorized")


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_a_service_account_token_is_refused(stack: Stack, method: str, path: str) -> None:
    token = stack.issuer.person_token(azp=SERVICE_ACCOUNT, aud=HOLDER, sid=None, sub="svc-1")
    headers = {"Authorization": f"Bearer {token}"}
    response = stack.client.request(method, path, headers=headers)
    assert response.status_code in (401, 403)
    assert response.json()["code"] in ("unauthorized", "forbidden")
    (row,) = stack.rows
    assert row["identity_kind"] == "service"


def test_a_person_without_a_data_role_reaches_their_own_data(stack: Stack) -> None:
    # The roles of Data grant work in Data; one's own data stays reachable without them.
    response = stack.client.get(f"{BASE}/data/summary", headers=stack.headers(roles=[]))
    assert response.status_code == 200


def test_another_released_caller_reaches_the_api_with_a_person_token(stack: Stack) -> None:
    # The allow list of the core decides which clients may call; Studio is released in the tests.
    response = stack.client.get(BASE, headers=stack.headers(azp=STUDIO))
    assert response.status_code == 200


def test_the_session_of_datas_own_interface_is_not_accepted(
    stack: Stack, issuer: FakeIssuer
) -> None:
    started = stack.client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    assert stack.client.get("/auth/callback", params=answer).status_code == 303
    _problem(stack.client.get(BASE), 401, "unauthorized")
