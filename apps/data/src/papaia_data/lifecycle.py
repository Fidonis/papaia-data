"""The listener of `POST /internal/lifecycle` for the core start gate (sicherheit §4.9 (2a)).

The core's lifecycle service asks Data to apply its erasure journal
(`{"action": "erasure-replay"}`) and to run its post-restore step
(`{"action": "post-restore"}`; Data has none, the answer carries no counts).
This route lives on a listener of its own, port 8443, with mutual TLS of the
platform PKI: the server presents Data's certificate, the client must present
one of the same CA, and the caller is the single common name of that
verified certificate. No header can name a caller, and the public port 8080
does not know the route. It is the only route the service answers while it
is behind its journal. Rights, body rules and the audit row of every request
come from the kit (`papaia_kit.erasure.LifecycleHandler`, via
`papaia_data.erasure.ErasureState`).

The listener runs inside the service process next to the public one, from
the start of the application to its end; without the three files
(`DATA_LIFECYCLE_CERT_FILE`, `_KEY_FILE`, `_CA_FILE`) it does not run.
"""

from __future__ import annotations

import asyncio
import re
import socket
import ssl
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Final

import uvicorn
from papaia_kit.correlation import CORRELATION_HEADER
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send
from uvicorn.protocols.http.h11_impl import H11Protocol

from papaia_data.erasure import ErasureState

__all__ = ["LIFECYCLE_PATH", "LIFECYCLE_PORT", "Listener", "TlsFiles", "caller_of"]

LIFECYCLE_PATH: Final = "/internal/lifecycle"
LIFECYCLE_PORT: Final = 8443
# The kit refuses a body over 1 KiB; reading stops a little after that.
_READ_LIMIT: Final = 4096
_CALLER_KEY: Final = "papaia_data.caller"
_CALLER = re.compile(r"[a-z][a-z0-9-]{0,62}")


@dataclass(frozen=True)
class TlsFiles:
    """Certificate and key of Data on this listener, and the CA its callers must come from."""

    cert: str
    key: str
    ca: str


def caller_of(peercert: Mapping[str, Any] | None) -> str | None:
    """The single common name of a verified client certificate, if it is a service name."""
    if not peercert:
        return None
    names = [
        value for rdn in peercert.get("subject") or () for key, value in rdn if key == "commonName"
    ]
    if len(names) != 1 or not isinstance(names[0], str) or not _CALLER.fullmatch(names[0]):
        return None
    return names[0]


def _with_caller(app: ASGIApp, caller: str | None) -> ASGIApp:
    async def bound(scope: Scope, receive: Receive, send: Send) -> None:
        await app({**scope, _CALLER_KEY: caller}, receive, send)

    return bound


class _CallerProtocol(H11Protocol):
    """HTTP/1.1 that hands the verified peer certificate's name to the application."""

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        tls = transport.get_extra_info("ssl_object")
        self.app = _with_caller(self.app, caller_of(tls.getpeercert() if tls else None))


def _app(state: ErasureState) -> ASGIApp:
    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        response: Response
        if scope["path"] != LIFECYCLE_PATH:
            response = JSONResponse({"code": "not_found"}, status_code=404)
        elif scope["method"] != "POST":
            response = JSONResponse({"code": "method_not_allowed"}, status_code=405)
        else:
            body = b""
            more = True
            while more and len(body) <= _READ_LIMIT:
                message = await receive()
                body += message.get("body", b"")
                more = message.get("more_body", False)
            headers = dict(scope.get("headers") or [])
            cid = headers.get(CORRELATION_HEADER.lower().encode("ascii"))
            answer = await state.handle_lifecycle(
                body,
                caller=scope.get(_CALLER_KEY),
                correlation_id=cid.decode("latin-1") if cid else None,
            )
            extra = {k: v for k, v in answer.headers.items() if k.lower() != "content-type"}
            response = JSONResponse(
                answer.body,
                status_code=answer.status,
                headers={**extra, "Cache-Control": "no-store"},
                media_type=answer.headers.get("Content-Type", "application/json"),
            )
        await response(scope, receive, send)

    return app


class _Server(uvicorn.Server):
    """The public server owns the process signals; this one stops with the application."""

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


class Listener:
    """Serves `POST /internal/lifecycle` over mutual TLS until `stop`."""

    def __init__(
        self,
        state: ErasureState,
        tls: TlsFiles,
        *,
        host: str = "0.0.0.0",  # noqa: S104 - inside the container; no host port is published
        port: int = LIFECYCLE_PORT,
    ) -> None:
        config = uvicorn.Config(
            _app(state),
            host=host,
            port=port,
            http=_CallerProtocol,
            lifespan="off",
            access_log=False,
            server_header=False,
            proxy_headers=False,
            ssl_certfile=tls.cert,
            ssl_keyfile=tls.key,
            ssl_ca_certs=tls.ca,
            ssl_cert_reqs=ssl.CERT_REQUIRED,
            log_config=None,
        )
        # Loads certificate, key and CA now: an unusable file stops the start
        # instead of leaving the core without its way in (ssl.SSLError, OSError).
        config.load()
        self._server = _Server(config)

    async def serve(self, sock: socket.socket | None = None) -> None:
        """Serve until `stop`; on `sock` when given (bound and listening), else on the port."""
        await self._server.serve(sockets=None if sock is None else [sock])

    def stop(self) -> None:
        self._server.should_exit = True
