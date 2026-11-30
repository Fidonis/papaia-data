"""Reachability probes of the database and the identity service, and the
container health check command."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from papaia_data import probe
from papaia_data.config import Settings
from papaia_data.health import database_probe, identity_probe

type Server = tuple[str, dict[str, tuple[int, bytes]]]


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, bytes]] = {}

    def do_GET(self) -> None:
        code, body = self.routes.get(self.path, (404, b"{}"))
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def server() -> Iterator[Server]:
    routes: dict[str, tuple[int, bytes]] = {}
    handler = type("Handler", (_Handler,), {"routes": routes})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", routes
    finally:
        httpd.shutdown()
        httpd.server_close()


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


def _settings(identity_url: str, db_port: int = 5432, internal_url: str | None = None) -> Settings:
    env = {
        "DATA_DB_HOST": "127.0.0.1",
        "DATA_DB_PORT": str(db_port),
        "DATA_DB_NAME": "data",
        "DATA_DB_USER": "data",
        "DATA_DB_PASSWORD": "not-a-real-password",
        "DATA_DB_SERVICE_PASSWORD": "not-a-real-service-password",
        "DATA_IDENTITY_URL": identity_url,
        "DATA_PUBLIC_URL": "https://data.example.invalid",
    }
    if internal_url is not None:
        env["DATA_IDENTITY_INTERNAL_URL"] = internal_url
    return Settings.from_env(env)


DISCOVERY = "/realms/papaia/.well-known/openid-configuration"


def test_identity_probe_accepts_the_discovery_document_of_the_issuer(server: Server) -> None:
    base, routes = server
    issuer = f"{base}/realms/papaia"
    routes[DISCOVERY] = (200, json.dumps({"issuer": issuer}).encode())
    assert asyncio.run(identity_probe(_settings(issuer))()) is True


# The issuer as the browser sees it; nothing answers there. The stack reaches
# the identity service under a different, internal address (the test server).
PUBLIC_ISSUER = "https://auth.example.invalid/realms/papaia"


def test_identity_probe_asks_the_internal_address_for_the_public_issuer(server: Server) -> None:
    base, routes = server
    routes[DISCOVERY] = (200, json.dumps({"issuer": PUBLIC_ISSUER}).encode())
    settings = _settings(PUBLIC_ISSUER, internal_url=f"{base}/realms/papaia")
    assert asyncio.run(identity_probe(settings)()) is True


def test_identity_probe_refuses_an_internal_answer_for_another_issuer(server: Server) -> None:
    base, routes = server
    routes[DISCOVERY] = (200, json.dumps({"issuer": f"{base}/realms/papaia"}).encode())
    settings = _settings(PUBLIC_ISSUER, internal_url=f"{base}/realms/papaia")
    assert asyncio.run(identity_probe(settings)()) is False


def test_identity_probe_compares_an_issuer_with_a_trailing_slash_unchanged(
    server: Server,
) -> None:
    base, routes = server
    issuer = "https://auth.example.invalid/tenant/"
    routes["/tenant/.well-known/openid-configuration"] = (
        200,
        json.dumps({"issuer": issuer}).encode(),
    )
    settings = _settings(issuer, internal_url=f"{base}/tenant/")
    assert asyncio.run(identity_probe(settings)()) is True
    # Without the slash the issuer is a different one.
    without = _settings(issuer.rstrip("/"), internal_url=f"{base}/tenant")
    assert asyncio.run(identity_probe(without)()) is False


@pytest.mark.parametrize(
    ("code", "body"),
    [
        (500, b"{}"),
        (200, b"not json"),
        (200, b"[]"),
        (200, json.dumps({"issuer": "https://elsewhere.example.invalid/realms/papaia"}).encode()),
    ],
)
def test_identity_probe_refuses_anything_else(server: Server, code: int, body: bytes) -> None:
    base, routes = server
    routes[DISCOVERY] = (code, body)
    assert asyncio.run(identity_probe(_settings(f"{base}/realms/papaia"))()) is False


def test_identity_probe_fails_when_nobody_listens() -> None:
    url = f"http://127.0.0.1:{_closed_port()}/realms/papaia"
    assert asyncio.run(identity_probe(_settings(url))()) is False


def test_database_probe_fails_when_nobody_listens() -> None:
    settings = _settings("https://auth.example.invalid/realms/papaia", db_port=_closed_port())
    assert asyncio.run(database_probe(settings)()) is False


SSL_REQUEST = bytes.fromhex("0000000804d2162f")


async def _ask_database(answer: bytes) -> tuple[bool, bytes]:
    """Run the probe against a server that answers the SSLRequest with `answer`."""
    received = bytearray()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        received.extend(await reader.readexactly(8))
        writer.write(answer)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        settings = _settings("https://auth.example.invalid/realms/papaia", db_port=port)
        result = await database_probe(settings)()
    return result, bytes(received)


@pytest.mark.parametrize("answer", [b"S", b"N"])
def test_database_probe_accepts_a_postgresql_answer(answer: bytes) -> None:
    result, received = asyncio.run(_ask_database(answer))
    assert result is True
    # The probe sends the SSLRequest and nothing else: no user, no password.
    assert received == SSL_REQUEST


@pytest.mark.parametrize("answer", [b"E", b"", b"HTTP/1.1 400"])
def test_database_probe_refuses_anything_else(answer: bytes) -> None:
    result, _ = asyncio.run(_ask_database(answer))
    assert result is False


@pytest.mark.parametrize(
    ("code", "status", "exit_code"),
    [(200, "ok", 0), (200, "degraded", 0), (503, "down", 1), (503, "degraded", 1)],
)
def test_health_check_command(server: Server, code: int, status: str, exit_code: int) -> None:
    base, routes = server
    routes["/healthz"] = (code, json.dumps({"status": status}).encode())
    assert probe.check(f"{base}/healthz") == exit_code


def test_health_check_command_refuses_an_unexpected_body(server: Server) -> None:
    base, routes = server
    routes["/healthz"] = (200, json.dumps({"status": "ok", "version": "1"}).encode())
    assert probe.check(f"{base}/healthz") == 1


def test_health_check_command_fails_when_nobody_listens() -> None:
    assert probe.check(f"http://127.0.0.1:{_closed_port()}/healthz") == 1
