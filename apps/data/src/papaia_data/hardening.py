"""Protective headers and input limits of every answer (DAT-27; d&a 1.1, sich 3.5).

One ASGI layer around the whole application, so no route, error page or
framework answer can go without it:

- Limits before any route runs: an address (path and query) of more than
  `MAX_TARGET_BYTES` and a body of more than `MAX_BODY_BYTES` (announced or
  streamed) are refused with 422 `PK-INPUT-001` in the `error.v1` envelope.
  Nothing of the input is echoed.
- Headers on every answer: a content policy (`DEFAULT_POLICY`; a page keeps
  its own, stricter-per-page policy from `papaia_data.ui.routes`), and
  `nosniff`, `DENY` framing, no referrer, isolation of the browsing context
  and of the resource, HSTS and no device permissions. A header a route set
  itself stays as it is.

Validation errors of the framework (`RequestValidationError`) are answered in
the same envelope, without the framework's echo of the input.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.correlation import accept_correlation_id
from papaia_kit.errors import CONTENT_TYPE, build_envelope

__all__ = [
    "DEFAULT_POLICY",
    "MAX_BODY_BYTES",
    "MAX_TARGET_BYTES",
    "SECURITY_HEADERS",
    "Hardening",
    "harden",
]

MAX_BODY_BYTES: Final = 1024 * 1024
MAX_TARGET_BYTES: Final = 8192
# Answers that are no page load nothing and may be framed by no one.
DEFAULT_POLICY: Final = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
SECURITY_HEADERS: Final[tuple[tuple[bytes, bytes], ...]] = (
    (b"content-security-policy", DEFAULT_POLICY.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
    (
        b"permissions-policy",
        b"camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()",
    ),
)
_INPUT: Final = "PK-INPUT-001"

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
App = Callable[[Scope, Receive, Send], Awaitable[None]]


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", ()):
        if key.lower() == name:
            return bytes(value).decode("latin-1")
    return None


def _refusal(scope: Scope) -> tuple[bytes, list[tuple[bytes, bytes]]]:
    cid = accept_correlation_id(_header(scope, CORRELATION_HEADER.lower().encode()))
    envelope = build_envelope(_INPUT, correlation_id=cid)
    body = json.dumps(envelope.to_dict()).encode()
    headers = [
        (b"content-type", CONTENT_TYPE.encode()),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"),
        (CORRELATION_HEADER.lower().encode(), cid.encode()),
        (b"connection", b"close"),
    ]
    return body, headers


def _with_headers(headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    present = {bytes(key).lower() for key, _ in headers}
    return [*headers, *((k, v) for k, v in SECURITY_HEADERS if k not in present)]


class Hardening:
    """The ASGI layer; `harden` puts it around an application."""

    def __init__(self, app: App) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def protected(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = _with_headers(list(message.get("headers", ())))
            await send(message)

        target = len(scope.get("raw_path") or scope["path"].encode()) + len(
            scope.get("query_string", b"")
        )
        if target > MAX_TARGET_BYTES or not self._length_ok(scope):
            await self._refuse(scope, protected)
            return
        body = await self._read(receive)
        if body is None:
            await self._refuse(scope, protected)
            return
        await self.app(scope, _replay(body, receive), protected)

    @staticmethod
    def _length_ok(scope: Scope) -> bool:
        announced = _header(scope, b"content-length")
        if announced is None:
            return True
        return announced.isascii() and announced.isdigit() and int(announced) <= MAX_BODY_BYTES

    @staticmethod
    async def _read(receive: Receive) -> list[Message] | None:
        """The request's body messages, or None once they pass the limit."""
        messages: list[Message] = []
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] != "http.request":
                return messages
            size += len(message.get("body", b""))
            if size > MAX_BODY_BYTES:
                return None
            if not message.get("more_body", False):
                return messages

    @staticmethod
    async def _refuse(scope: Scope, send: Send) -> None:
        body, headers = _refusal(scope)
        await send({"type": "http.response.start", "status": 422, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def _replay(messages: list[Message], receive: Receive) -> Receive:
    pending = list(messages)

    async def replayed() -> Message:
        if pending:
            return pending.pop(0)
        return await receive()

    return replayed


async def _validation(request: Request, _: Exception) -> JSONResponse:
    """A framework validation error as the envelope, without the input it carried."""
    cid = accept_correlation_id(request.headers.get(CORRELATION_HEADER))
    envelope = build_envelope(_INPUT, correlation_id=cid)
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={"Cache-Control": "no-store", CORRELATION_HEADER: cid},
        media_type=CONTENT_TYPE,
    )


def harden(app: FastAPI) -> None:
    """Answer validation errors in the envelope and wrap every request in `Hardening`."""
    app.add_exception_handler(RequestValidationError, _validation)
    app.add_middleware(Hardening)
