"""One tool call over the streamable HTTP transport of MCP (d&a 1.5 no. 4).

Each call is a session of its own: `initialize`, `notifications/initialized`,
`tools/call`, then `DELETE` of the session. Nothing is kept between calls, so
no connection, session or token of one person serves another. The request
headers come from the exchanged token (`Authorization`, correlation id and,
in a chain, the origin as information). No proxy of the environment is used,
no redirect is followed, answers are capped at `MAX_RESPONSE`.

A refusal answered as a JSON-RPC error counts by the class of the kit's
envelope in `error.data`; the source's texts are never passed on.

`TIMEOUT` bounds the whole call, all of its requests together: before each
blocking step the socket gets the time left until the deadline, and a source
that sends its answer byte by byte is cut off at the deadline as well. A call
may bring a shorter time limit of its source and an `Abort`: triggered from
another thread (a locked source), it shuts the socket of the running request
down, so the call ends at once with `source_locked` and the source sees the
connection close.
"""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import SplitResult, urlsplit

from papaia_kit.errors import ErrorClass, parse_envelope

PROTOCOL_VERSION: Final = "2025-06-18"
MAX_RESPONSE: Final = 4 * 1024 * 1024
MAX_CONTENT: Final = 1000
TIMEOUT: Final = 30.0
SESSION_HEADER: Final = "Mcp-Session-Id"
_CHUNK: Final = 64 * 1024
_DENIED_STATUS: Final = frozenset({401, 403, 404})


class ToolCallFailed(Exception):  # noqa: N818 - outcome of a call, mapped to a SourceError
    def __init__(self, error_class: ErrorClass, reason: str) -> None:
        super().__init__(reason)
        self.error_class = error_class
        self.reason = reason


@dataclass(frozen=True)
class ToolResult:
    """What the tool answered; `is_error` is the tool's own refusal."""

    content: tuple[Mapping[str, Any], ...]
    structured: Mapping[str, Any] | None
    is_error: bool


class Abort:
    """Ends a running call from another thread; once triggered it stays triggered."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._triggered = False
        self._sockets: set[socket.socket] = set()

    @property
    def triggered(self) -> bool:
        return self._triggered

    def trigger(self) -> None:
        with self._lock:
            self._triggered = True
            sockets = list(self._sockets)
        for sock in sockets:
            _shut(sock)

    def attach(self, sock: socket.socket) -> None:
        """Watch the socket of a request; a triggered abort shuts it down at once."""
        with self._lock:
            self._sockets.add(sock)
            triggered = self._triggered
        if triggered:
            _shut(sock)

    def detach(self, sock: socket.socket) -> None:
        with self._lock:
            self._sockets.discard(sock)


def _shut(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        # Already closed by the request itself.
        return


def _locked() -> ToolCallFailed:
    return ToolCallFailed(ErrorClass.UPSTREAM_UNAVAILABLE, "source_locked")


class _Deadline:
    """The end of one call; every blocking step gets the time left."""

    def __init__(self, seconds: float, clock: Callable[[], float], abort: Abort) -> None:
        self._clock = clock
        self._end = clock() + seconds
        self.abort = abort

    def left(self) -> float:
        """Seconds left; `source_locked` once aborted, `source_timeout` once passed."""
        if self.abort.triggered:
            raise _locked()
        remaining = self._end - self._clock()
        if remaining <= 0:
            raise ToolCallFailed(ErrorClass.UPSTREAM_UNAVAILABLE, "source_timeout")
        return remaining

    def passed(self) -> bool:
        return self._clock() >= self._end


@dataclass(frozen=True)
class _Answer:
    status: int
    content_type: str
    session: str | None
    body: bytes


def _target(address: str) -> SplitResult:
    """The parts of a source address; only http(s) without credentials."""
    try:
        parts = urlsplit(address)
        port = parts.port
    except ValueError:
        raise _contract("source_address") from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or (port is not None and port <= 0)
    ):
        raise _contract("source_address")
    return parts


def _contract(reason: str) -> ToolCallFailed:
    return ToolCallFailed(ErrorClass.CONTRACT_MISMATCH, reason)


def _messages(content_type: str, body: bytes) -> list[Any]:
    """JSON-RPC messages of an `application/json` or `text/event-stream` answer."""
    try:
        if content_type.startswith("text/event-stream"):
            messages: list[Any] = []
            for event in body.decode().replace("\r\n", "\n").split("\n\n"):
                data = [line[5:].lstrip() for line in event.split("\n") if line.startswith("data:")]
                if data:
                    messages.append(json.loads("\n".join(data)))
            return messages
        if content_type.startswith("application/json"):
            return [json.loads(body)]
    except ValueError:
        raise _contract("source_answer_not_json") from None
    raise _contract("source_answer_type")


def _refusal(error: Any) -> ToolCallFailed:
    """The refusal of a source answered as a JSON-RPC error.

    A source of the platform puts the kit's `error.v1` envelope into
    `error.data`; its class decides, and the source's own code is kept as the
    reason word for the log. The texts of the source (`error.message` and the
    envelope's texts) are never read on: a person sees only the kit's texts
    for the class. An error without a valid envelope is a source that does
    not keep the contract.
    """
    data = error.get("data") if isinstance(error, dict) else None
    try:
        envelope = parse_envelope(data)
    except (ValueError, TypeError, KeyError):
        return _contract("source_rpc_error")
    code = envelope.contract_code
    reason = f"source_{code}" if code else "source_refused"
    if envelope.error_class is ErrorClass.UNAUTHENTICATED:
        # The source refused the exchanged token, as with HTTP 401: the
        # person's own sign-in at Data is not affected.
        return ToolCallFailed(ErrorClass.FORBIDDEN_OR_NOT_FOUND, reason)
    return ToolCallFailed(envelope.error_class, reason)


def _result(payload: Any) -> ToolResult:
    if not isinstance(payload, dict):
        raise _contract("tool_result_not_object")
    content = payload.get("content", [])
    structured = payload.get("structuredContent")
    is_error = payload.get("isError", False)
    if (
        not isinstance(content, list)
        or len(content) > MAX_CONTENT
        or not all(isinstance(item, dict) for item in content)
        or not (structured is None or isinstance(structured, dict))
        or not isinstance(is_error, bool)
    ):
        raise _contract("tool_result_malformed")
    return ToolResult(tuple(content), structured, is_error)


class McpTransport:
    """HTTP client of a catalog source's MCP surface."""

    def __init__(
        self, *, timeout: float = TIMEOUT, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._timeout = timeout
        self._clock = clock

    def call(  # noqa: PLR0913 - one tool call with its limits
        self,
        address: str,
        name: str,
        arguments: Mapping[str, Any],
        headers: Mapping[str, str],
        *,
        timeout: float | None = None,
        abort: Abort | None = None,
    ) -> ToolResult:
        """Run tool `name`; `timeout` may only shorten the transport's own limit."""
        target = _target(address)
        seconds = self._timeout if timeout is None else min(timeout, self._timeout)
        deadline = _Deadline(seconds, self._clock, abort or Abort())
        sent = {
            **headers,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        hello = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "papaia-data", "version": "0.1.0"},
        }
        answer, session = self._rpc(
            target, deadline, sent, method="initialize", params=hello, rpc_id=1
        )
        version = answer.get("protocolVersion") if isinstance(answer, dict) else None
        if not isinstance(version, str) or len(version) > 32:  # noqa: PLR2004 - bound of a date
            raise _contract("source_handshake")
        sent["MCP-Protocol-Version"] = version
        if session is not None:
            sent[SESSION_HEADER] = session
        try:
            initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            self._post(target, deadline, sent, initialized)
            call = {"name": name, "arguments": dict(arguments)}
            payload, _ = self._rpc(
                target, deadline, sent, method="tools/call", params=call, rpc_id=2
            )
        finally:
            if session is not None:
                self._delete(target, deadline, sent)
        return _result(payload)

    def _rpc(  # noqa: PLR0913 - one JSON-RPC request with its deadline
        self,
        target: SplitResult,
        deadline: _Deadline,
        headers: Mapping[str, str],
        *,
        method: str,
        params: Mapping[str, Any],
        rpc_id: int,
    ) -> tuple[Any, str | None]:
        message = {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params}
        content_type, body, session = self._post(target, deadline, headers, message)
        for answer in _messages(content_type, body):
            if isinstance(answer, dict) and answer.get("id") == rpc_id:
                if "error" in answer:
                    raise _refusal(answer["error"])
                return answer.get("result"), session
        raise _contract("source_no_answer")

    def _post(
        self,
        target: SplitResult,
        deadline: _Deadline,
        headers: Mapping[str, str],
        message: Mapping[str, Any],
    ) -> tuple[str, bytes, str | None]:
        answer = self._request(target, deadline, "POST", headers, json.dumps(message).encode())
        if answer.status in _DENIED_STATUS:
            raise ToolCallFailed(ErrorClass.FORBIDDEN_OR_NOT_FOUND, "source_refused")
        if not 200 <= answer.status < 300:  # noqa: PLR2004 - HTTP success range
            # A redirect is not followed; any other status is a failed source.
            raise ToolCallFailed(ErrorClass.UPSTREAM_UNAVAILABLE, "source_failed")
        return answer.content_type, answer.body, answer.session

    def _delete(self, target: SplitResult, deadline: _Deadline, headers: Mapping[str, str]) -> None:
        if deadline.passed() or deadline.abort.triggered:
            # The source ends an idle session itself; no time is added for it.
            return
        try:
            self._request(target, deadline, "DELETE", headers, None)
        except ToolCallFailed:
            # A failed goodbye changes no result.
            return

    def _request(
        self,
        target: SplitResult,
        deadline: _Deadline,
        method: str,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> _Answer:
        """One HTTP request within the deadline; a read never outlasts it."""
        kind = (
            http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
        )
        connection = kind(target.hostname or "", target.port, timeout=deadline.left())
        path = (target.path or "/") + (f"?{target.query}" if target.query else "")
        response: http.client.HTTPResponse | None = None
        sock: socket.socket | None = None
        try:
            connection.connect()
            sock = connection.sock
            if sock is None:
                raise ToolCallFailed(ErrorClass.UPSTREAM_UNAVAILABLE, "source_unreachable")
            deadline.abort.attach(sock)
            sock.settimeout(deadline.left())
            connection.request(method, path, body=body, headers=dict(headers))
            sock.settimeout(deadline.left())
            response = connection.getresponse()
            answer = _Answer(
                response.status,
                response.getheader("Content-Type", "") or "",
                response.getheader(SESSION_HEADER),
                b"" if method == "DELETE" else self._read(response, sock, deadline),
            )
        except ToolCallFailed:
            if deadline.abort.triggered:
                raise _locked() from None
            raise
        except TimeoutError:
            if deadline.abort.triggered:
                raise _locked() from None
            reason = "source_timeout" if deadline.passed() else "source_unreachable"
            raise ToolCallFailed(ErrorClass.UPSTREAM_UNAVAILABLE, reason) from None
        except (OSError, http.client.HTTPException, ValueError):
            if deadline.abort.triggered:
                raise _locked() from None
            raise ToolCallFailed(ErrorClass.UPSTREAM_UNAVAILABLE, "source_unreachable") from None
        finally:
            if sock is not None:
                deadline.abort.detach(sock)
            # The response holds the socket until it is closed as well.
            if response is not None:
                response.close()
            connection.close()
        if deadline.abort.triggered:
            # A shut socket may look like a short, complete answer.
            raise _locked()
        return answer

    @staticmethod
    def _read(
        response: http.client.HTTPResponse, sock: socket.socket, deadline: _Deadline
    ) -> bytes:
        """The body in pieces, each read bounded by the time left; capped at `MAX_RESPONSE`."""
        if not 200 <= response.status < 300:  # noqa: PLR2004 - HTTP success range
            return b""
        parts: list[bytes] = []
        size = 0
        # The response closes the socket once the whole body is read.
        while not response.isclosed():
            sock.settimeout(deadline.left())
            piece = response.read1(_CHUNK)
            if not piece:
                break
            size += len(piece)
            if size > MAX_RESPONSE:
                raise _contract("source_answer_too_large")
            parts.append(piece)
        return b"".join(parts)
