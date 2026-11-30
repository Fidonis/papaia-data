"""Studio as Data finds it in the catalog, and how Data reads Studio's answer (d&a 1.11).

Without Studio's entry in the platform catalog the handover is not offered
(DAT-18-A5). Studio's answer is read strictly: a draft address must be an
https address, a refusal is named by its kind (contract version, right,
unavailable) and Studio's own code, never by its text (DAT-17-A4, DAT-18-A6).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from studio_double import DRAFT_URL, HANDOVER_URL, FakeGateway, catalog, studio_entry

from papaia_data.handover.studio import (
    Accepted,
    JsonTransport,
    Refused,
    Studio,
    handover_url,
)

TOKEN = "exchanged-token-of-the-test"
CORRELATION = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
DOCUMENT = {"contract_version": "papaia.data-handover/1"}


def test_handover_address_comes_from_the_catalog_entry_of_studio() -> None:
    assert handover_url(catalog(studio_entry())) == HANDOVER_URL


def test_trailing_slash_of_the_address_is_not_doubled() -> None:
    entry = studio_entry(address="https://studio-gateway:8443/")
    assert handover_url(catalog(entry)) == HANDOVER_URL


@pytest.mark.parametrize(
    "entry",
    [
        studio_entry(state="stopped"),
        studio_entry(audience="papaia-other"),
        studio_entry(identity=["service"]),
        studio_entry(operations=[]),
    ],
    ids=["stopped", "other-audience", "no-person", "no-handover-operation"],
)
def test_handover_is_not_offered_without_a_usable_entry(entry: dict[str, Any]) -> None:
    assert handover_url(catalog(entry)) is None


def test_handover_is_not_offered_without_a_catalog() -> None:
    assert handover_url(None) is None
    assert handover_url(catalog()) is None


def test_send_posts_the_object_with_the_exchanged_token() -> None:
    gateway = FakeGateway()
    studio = Studio(lambda: catalog(studio_entry()), gateway)
    outcome = studio.send(HANDOVER_URL, TOKEN, DOCUMENT, CORRELATION)
    assert outcome == Accepted(draft_id="d-1", draft_url=DRAFT_URL)
    (call,) = gateway.calls
    assert call["url"] == HANDOVER_URL
    assert call["body"] == DOCUMENT
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert call["headers"]["Content-Type"] == "application/json"
    assert call["headers"]["X-Papaia-Correlation-Id"] == CORRELATION
    assert 0 < call["timeout"] <= 30


def test_a_repeated_handover_answer_is_accepted() -> None:
    gateway = FakeGateway()
    gateway.reply = (200, json.dumps({"draft_id": "d-1", "draft_url": DRAFT_URL}).encode())
    outcome = Studio(lambda: None, gateway).send(HANDOVER_URL, TOKEN, DOCUMENT, CORRELATION)
    assert outcome == Accepted(draft_id="d-1", draft_url=DRAFT_URL)


@pytest.mark.parametrize(
    ("status", "code", "error_class", "expected"),
    [
        (422, "STUDIO-HANDOVER-001", "invalid_input", Refused("contract", "STUDIO-HANDOVER-001")),
        (
            403,
            "STUDIO-BUILD-001",
            "forbidden_or_not_found",
            Refused("right", "STUDIO-BUILD-001"),
        ),
        (401, "PK-AUTH-001", "unauthenticated", Refused("right", "PK-AUTH-001")),
        (503, "PK-UPSTREAM-001", "upstream_unavailable", Refused("unavailable", "PK-UPSTREAM-001")),
        (500, "PK-INTERNAL-001", "internal_error", Refused("unavailable", "PK-INTERNAL-001")),
    ],
)
def test_refusals_of_studio_are_named(
    status: int, code: str, error_class: str, expected: Refused
) -> None:
    gateway = FakeGateway()
    gateway.refuse(status, code, error_class)
    outcome = Studio(lambda: None, gateway).send(HANDOVER_URL, TOKEN, DOCUMENT, CORRELATION)
    assert outcome == expected


@pytest.mark.parametrize(
    "reply",
    [
        (201, b"not json"),
        (201, b"[]"),
        (201, json.dumps({"draft_id": "d-1"}).encode()),
        (201, json.dumps({"draft_id": "d-1", "draft_url": "http://studio/x"}).encode()),
        (201, json.dumps({"draft_id": "d-1", "draft_url": "https://u:p@studio/x"}).encode()),
        (201, json.dumps({"draft_id": "d 1", "draft_url": DRAFT_URL}).encode()),
        (201, json.dumps({"draft_id": "d-1", "draft_url": DRAFT_URL + "\n"}).encode()),
        (201, json.dumps({"draft_id": "d-1", "draft_url": "https://s/" + "a" * 2048}).encode()),
        (302, b""),
        (422, b"<html>"),
        (422, json.dumps({"code": "not a code\nX"}).encode()),
    ],
)
def test_a_malformed_answer_is_never_taken_as_a_draft(reply: tuple[int, bytes]) -> None:
    gateway = FakeGateway()
    gateway.reply = reply
    outcome = Studio(lambda: None, gateway).send(HANDOVER_URL, TOKEN, DOCUMENT, CORRELATION)
    assert isinstance(outcome, Refused)
    assert outcome.studio_code is None


def test_an_unreachable_studio_is_unavailable() -> None:
    gateway = FakeGateway()
    gateway.reply = OSError("connection refused")
    outcome = Studio(lambda: None, gateway).send(HANDOVER_URL, TOKEN, DOCUMENT, CORRELATION)
    assert outcome == Refused("unavailable", None)


# --- the standard library transport ------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    seen: list[dict[str, Any]] = []
    answer: tuple[int, bytes, dict[str, str]] = (201, b"{}", {})

    def do_POST(self) -> None:  # noqa: N802 - name given by the standard library
        length = int(self.headers.get("Content-Length", "0"))
        _Handler.seen.append(
            {"path": self.path, "body": self.rfile.read(length), "headers": dict(self.headers)}
        )
        status, payload, headers = _Handler.answer
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: object) -> None:
        return None


@pytest.fixture
def server() -> Iterator[str]:
    _Handler.seen = []
    httpd = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}/api/v1/handover"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_transport_posts_json_and_returns_status_and_body(server: str) -> None:
    _Handler.answer = (201, b'{"draft_id": "d-1"}', {})
    status, answer = JsonTransport().post_json(
        server, b'{"a": 1}', {"Content-Type": "application/json"}, 5.0
    )
    assert (status, answer) == (201, b'{"draft_id": "d-1"}')
    (seen,) = _Handler.seen
    assert (seen["path"], seen["body"]) == ("/api/v1/handover", b'{"a": 1}')


def test_transport_returns_error_statuses(server: str) -> None:
    _Handler.answer = (422, b'{"code": "STUDIO-HANDOVER-001"}', {})
    status, _ = JsonTransport().post_json(server, b"{}", {}, 5.0)
    assert status == 422


def test_transport_follows_no_redirect(server: str) -> None:
    _Handler.answer = (307, b"", {"Location": "https://elsewhere.invalid/"})
    status, _ = JsonTransport().post_json(server, b"{}", {}, 5.0)
    assert status == 307


def test_transport_refuses_a_large_answer(server: str) -> None:
    _Handler.answer = (201, b"x" * (JsonTransport.MAX_RESPONSE + 1), {})
    with pytest.raises(OSError, match="larger"):
        JsonTransport().post_json(server, b"{}", {}, 5.0)


def test_transport_refuses_other_schemes() -> None:
    with pytest.raises(OSError, match="https"):
        JsonTransport().post_json("file:///etc/passwd", b"{}", {}, 5.0)
