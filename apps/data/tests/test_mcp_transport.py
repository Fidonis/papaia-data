"""The MCP transport refuses every answer that is not a well-formed tool result."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from papaia_kit.errors import build_envelope

from papaia_data.sources.mcp import (
    MAX_CONTENT,
    McpTransport,
    ToolCallFailed,
    _messages,
    _result,
)

SEARCH = {"query": "x"}


@pytest.mark.parametrize(
    ("content_type", "body", "reason"),
    [
        ("application/json", b"{not json", "source_answer_not_json"),
        ("text/event-stream", b"data: {not json\n\n", "source_answer_not_json"),
        ("text/html", b"<p>", "source_answer_type"),
    ],
)
def test_answers_that_are_no_json_rpc_are_refused(
    content_type: str, body: bytes, reason: str
) -> None:
    with pytest.raises(ToolCallFailed) as refused:
        _messages(content_type, body)
    assert (refused.value.error_class, refused.value.reason) == ("contract_mismatch", reason)


def test_event_streams_carry_several_messages() -> None:
    body = b'event: message\r\ndata: {"id": 1}\r\n\r\n: comment\n\ndata: {"id": 2}\n\n'
    assert _messages("text/event-stream", body) == [{"id": 1}, {"id": 2}]


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"content": "text"},
        {"content": [1]},
        {"content": [{}] * (MAX_CONTENT + 1)},
        {"content": [], "structuredContent": [1]},
        {"content": [], "isError": "no"},
    ],
    ids=["list", "content-text", "content-item", "too-many", "structured-list", "is-error-text"],
)
def test_malformed_tool_results_are_refused(payload: Any) -> None:
    with pytest.raises(ToolCallFailed) as refused:
        _result(payload)
    assert refused.value.error_class == "contract_mismatch"


def test_only_http_addresses_are_called() -> None:
    with pytest.raises(ToolCallFailed) as refused:
        McpTransport().call("file:///etc/passwd", "search", SEARCH, {})
    assert refused.value.reason == "source_address"


class _Answers:
    """Per JSON-RPC method the answer the server double gives: (status, body, type)."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[int, bytes, str]] = {}
        self.session = True
        self.deletes = 0
        # Seconds between the bytes of a slowly sent tools/call answer.
        self.trickle: float | None = None


def _handler(state: _Answers) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return None

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            if state.session:
                self.send_header("Mcp-Session-Id", "session-1")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_DELETE(self) -> None:  # noqa: N802 - http.server naming
            state.deletes += 1
            self._send(500, b"", "text/plain")

        def _trickle(self, gap: float) -> None:
            body = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": []}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                for index in range(len(body)):
                    self.wfile.write(body[index : index + 1])
                    self.wfile.flush()
                    time.sleep(gap)
            except OSError:
                return

        def do_POST(self) -> None:  # noqa: N802 - http.server naming
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = message["method"]
            if method == "tools/call" and state.trickle is not None:
                self._trickle(state.trickle)
            elif method in state.answers:
                self._send(*state.answers[method])
            elif method == "initialize":
                result = {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}}
                self._send(200, json.dumps(result).encode(), "application/json")
            else:
                self._send(202, b"", "application/json")

    return Handler


@pytest.fixture
def state() -> _Answers:
    return _Answers()


@pytest.fixture
def address(state: _Answers) -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
    threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _json(message: dict[str, Any]) -> tuple[int, bytes, str]:
    return 200, json.dumps(message).encode(), "application/json"


_RPC_ERROR = {"jsonrpc": "2.0", "id": 2, "error": {"code": -32602}}
_OTHER_ID = {"jsonrpc": "2.0", "id": 9, "result": {}}
_CID = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"


def _refused(code: str, contract_code: str | None) -> dict[str, Any]:
    """A refusal as a platform source answers it: the kit envelope in `error.data`."""
    envelope = build_envelope(code, correlation_id=_CID, contract_code=contract_code)
    error = {"code": -32000, "message": "text of the source", "data": envelope.to_dict()}
    return {"jsonrpc": "2.0", "id": 2, "error": error}


_GUARD = _refused("PK-INPUT-001", "statement_not_allowed")
_LOCKED = _refused("PK-UPSTREAM-001", "source_locked")
_NO_CODE = _refused("PK-ACCESS-001", None)
_TOKEN = _refused("PK-AUTH-001", "invalid_token")
_FORGED = {**_GUARD, "error": {**_GUARD["error"], "data": {**_GUARD["error"]["data"]}}}
_FORGED["error"]["data"]["class"] = "forbidden_or_not_found"
_NO_VERSION = {"jsonrpc": "2.0", "id": 1, "result": {}}


@pytest.mark.parametrize(
    ("method", "answer", "expected"),
    [
        ("tools/call", _json(_RPC_ERROR), ("contract_mismatch", "source_rpc_error")),
        ("tools/call", _json(_OTHER_ID), ("contract_mismatch", "source_no_answer")),
        ("tools/call", (500, b"", "text/plain"), ("upstream_unavailable", "source_failed")),
        ("tools/call", (404, b"", "text/plain"), ("forbidden_or_not_found", "source_refused")),
        ("initialize", _json(_NO_VERSION), ("contract_mismatch", "source_handshake")),
        ("tools/call", _json(_GUARD), ("invalid_input", "source_statement_not_allowed")),
        ("tools/call", _json(_LOCKED), ("upstream_unavailable", "source_source_locked")),
        ("tools/call", _json(_NO_CODE), ("forbidden_or_not_found", "source_refused")),
        ("tools/call", _json(_TOKEN), ("forbidden_or_not_found", "source_invalid_token")),
        ("tools/call", _json(_FORGED), ("contract_mismatch", "source_rpc_error")),
    ],
    ids=[
        "rpc-error",
        "other-id",
        "server-error",
        "not-found",
        "no-version",
        "envelope-guard",
        "envelope-locked",
        "envelope-no-code",
        "envelope-token",
        "envelope-forged",
    ],
)
def test_failed_calls_are_classified(
    state: _Answers,
    address: str,
    method: str,
    answer: tuple[int, bytes, str],
    expected: tuple[str, str],
) -> None:
    state.answers[method] = answer
    with pytest.raises(ToolCallFailed) as refused:
        McpTransport().call(address, "search", SEARCH, {})
    assert (refused.value.error_class, refused.value.reason) == expected
    # A session that was opened is ended, even when the source refuses to end it.
    assert state.deletes == (0 if method == "initialize" else 1)


def test_a_session_less_source_and_an_oversized_answer(
    state: _Answers, address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = {"jsonrpc": "2.0", "id": 2, "result": {"content": []}}
    state.answers["tools/call"] = _json(result)
    state.session = False
    # Without a session id there is no session to end.
    assert McpTransport().call(address, "search", SEARCH, {}).content == ()
    assert state.deletes == 0
    monkeypatch.setattr("papaia_data.sources.mcp.MAX_RESPONSE", 10)
    with pytest.raises(ToolCallFailed) as refused:
        McpTransport().call(address, "search", SEARCH, {})
    assert refused.value.reason == "source_answer_too_large"


def test_a_slowly_answering_source_is_cut_off_at_the_total_deadline(
    state: _Answers, address: str
) -> None:
    # Every single byte arrives well within the deadline; the call as a whole
    # does not, and ends at the deadline instead of after the whole answer.
    state.trickle = 0.05
    started = time.monotonic()
    with pytest.raises(ToolCallFailed) as refused:
        McpTransport(timeout=0.5).call(address, "search", SEARCH, {})
    elapsed = time.monotonic() - started
    assert (refused.value.error_class, refused.value.reason) == (
        "upstream_unavailable",
        "source_timeout",
    )
    assert elapsed < 1.5  # noqa: PLR2004 - deadline plus scheduling slack


def test_addresses_with_credentials_are_not_called() -> None:
    with pytest.raises(ToolCallFailed) as refused:
        McpTransport().call("http://user:secret@127.0.0.1:9/mcp", "search", SEARCH, {})
    assert refused.value.reason == "source_address"
