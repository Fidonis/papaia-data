"""A tool server double and a rendered platform catalog for the source tests.

`ToolServer` speaks the streamable HTTP transport of MCP on 127.0.0.1 (one
session per call: `initialize`, `notifications/initialized`, `tools/call`,
`DELETE`). It checks every bearer token with the kit's check chain as a real
catalog source does (audience `mcp-<name>`, `upstream_origins` of the chain
holder from the catalog), so a test reads `principals` to see what the source
saw: subject, caller, audience and origin. No token is stored beyond the test.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from identity_double import HOLDER, ISSUER, STUDIO, UI
from papaia_kit.authz import (
    AuthzDenied,
    AzpAllowList,
    CheckChain,
    Effect,
    KeyProvider,
    Principal,
    ServerConfig,
    bearer_token,
)
from papaia_kit.authz import Request as ChainRequest
from papaia_kit.catalog import content_hash

SESSION = "b6f3c2d1-session-of-the-double"
_TEXT = {"de": "Suche", "en": "Search"}
_ANY = {"type": "object"}


def operation(name: str, effect: str = "read", **extra: Any) -> dict[str, Any]:
    op: dict[str, Any] = {
        "name": name,
        "version": 1,
        "title": _TEXT,
        "via": "tools",
        "effect": effect,
        "retry": "safe" if effect == "read" else "at_most_once",
        "input_schema": extra.pop(
            "input_schema",
            {
                "type": "object",
                "properties": {"query": {"type": "string", "maxLength": 200}},
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        "output_schema": _ANY,
        "data_class_max": "internal",
        "rights_check": "server",
        **extra,
    }
    if effect != "read":
        op["resource"] = {"type": "document", "id_field": "id"}
    return op


def entry(
    entry_id: str, audience: str, address: str, operations: list[dict[str, Any]], **extra: Any
) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "id": entry_id,
        "provider": entry_id,
        "version": "1.0.0",
        "kind": "mcp",
        "title": {"de": entry_id.title(), "en": entry_id.title()},
        "identity": ["person"],
        "trust": "addon",
        "address": address,
        "audience": audience,
        "operations": operations,
        **extra,
    }
    raw["content_hash"] = content_hash(raw)
    return raw


def write_catalog(path: Path, entries: list[dict[str, Any]]) -> None:
    document = {
        "format": "papaia.platform-services/1",
        "generated_at": "2026-11-23T09:00:00Z",
        "addon_api": 12,
        "identity": {
            "issuer": ISSUER,
            "token_endpoint_internal": "https://keycloak:8443/realms/papaia/token",
            "jwks_uri_internal": "https://keycloak:8443/realms/papaia/certs",
        },
        "services": entries,
        "models": [],
    }
    path.write_text(json.dumps(document), encoding="utf-8")


@dataclass
class ToolServer:
    """Tool server double for one audience; `deny` names persons the source refuses."""

    audience: str
    keys: KeyProvider
    # The clock of the identity service double, so its tokens are current.
    clock: Callable[[], float] = time.time
    deny: set[str] = field(default_factory=set)
    # "tool": the source answers a tool error; "http": it answers 403.
    deny_with: str = "tool"
    sse: bool = True
    principals: list[Principal] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    deleted: int = 0
    # Answer per call: (person, tool, arguments) -> structured content, or
    # None for the tool's own refusal. Without it every call answers a count of 2.
    answer: Callable[[str, str, dict[str, Any]], dict[str, Any] | None] | None = None
    # Tools with an answer of their own: name -> (principal, arguments) ->
    # `{"result": ...}` or `{"error": ...}` of the JSON-RPC answer.
    tools: dict[str, Callable[[Principal, dict[str, Any]], dict[str, Any]]] = field(
        default_factory=dict
    )
    # Seconds the tool takes before it answers; `active` and `peak` record how
    # many tool calls ran at the same time, `ended` those whose caller hung up.
    delay: float = 0.0
    active: int = 0
    peak: int = 0
    ended: int = 0
    # Rows of `structuredContent`; None answers a count only.
    answer_rows: int | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        allowlist = AzpAllowList.from_dict(
            {"version": 1, "audiences": {self.audience: {HOLDER: ["read"], UI: ["read"]}}}
        )
        config = ServerConfig(
            audience=self.audience,
            issuer=ISSUER,
            trust="addon",
            writer=self.audience,
            allowlist=allowlist,
            upstream_origins={HOLDER: [STUDIO]},
        )
        self.chain = CheckChain(
            config, self.keys, audit=self.rows.append, revocations=None, clock=self.clock
        )

    def check(self, headers: Mapping[str, str]) -> Principal | None:
        request = ChainRequest(
            f"{self.audience}.tools",
            "tools_call",
            Effect.READ,
            correlation_id=headers.get("X-Papaia-Correlation-Id"),
            origin_header=headers.get("X-Papaia-Origin-Azp"),
            # The source's own roles are not part of these tests.
            roles=frozenset(),
            no_role_required=True,
        )
        try:
            return self.chain.check(bearer_token(headers.get("Authorization")) or "", request)
        except AuthzDenied:
            return None


def _handler(server: ToolServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return None

        def _send(self, status: int, body: bytes = b"", content_type: str = "") -> None:
            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            self.send_header("Mcp-Session-Id", SESSION)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _reply(self, message: dict[str, Any]) -> None:
            body = json.dumps(message).encode()
            if server.sse:
                self._send(200, b"event: message\ndata: " + body + b"\n\n", "text/event-stream")
            else:
                self._send(200, body, "application/json")

        def do_DELETE(self) -> None:  # noqa: N802 - http.server naming
            server.deleted += 1
            self._send(200)

        def do_POST(self) -> None:  # noqa: N802 - http.server naming
            headers = dict(self.headers.items())
            server.headers.append(headers)
            principal = server.check(headers)
            if principal is None:
                self._send(401, b"{}", "application/json")
                return
            length = int(headers.get("Content-Length", "0"))
            message = json.loads(self.rfile.read(length))
            method = message.get("method")
            if method == "initialize":
                result = {"protocolVersion": message["params"]["protocolVersion"]}
                self._reply({"jsonrpc": "2.0", "id": message["id"], "result": result})
                return
            if method == "notifications/initialized":
                self._send(202)
                return
            assert headers.get("Mcp-Session-Id") == SESSION
            server.principals.append(principal)
            server.calls.append(message["params"])
            refused = {"content": [{"type": "text", "text": "no access"}], "isError": True}
            if server.delay and not self._work(server.delay):
                return
            if principal.sub in server.deny:
                if server.deny_with == "http":
                    self._send(403, b"{}", "application/json")
                    return
                result = refused
            elif message["params"]["name"] in server.tools:
                tool = server.tools[message["params"]["name"]]
                answer = tool(principal, message["params"].get("arguments", {}))
                self._reply({"jsonrpc": "2.0", "id": message["id"], **answer})
                return
            elif server.answer is not None:
                params = message["params"]
                structured = server.answer(principal.sub, params["name"], params["arguments"])
                result = refused
                if structured is not None:
                    result = {
                        "content": [{"type": "text", "text": json.dumps(structured)}],
                        "structuredContent": structured,
                        "isError": False,
                    }
            elif server.answer_rows is not None:
                rows = [{"n": n} for n in range(server.answer_rows)]
                result = {"content": [], "structuredContent": {"rows": rows}, "isError": False}
            else:
                result = {
                    "content": [{"type": "text", "text": "2 documents"}],
                    "structuredContent": {"count": 2},
                    "isError": False,
                }
            self._reply({"jsonrpc": "2.0", "id": message["id"], "result": result})

        def _work(self, seconds: float) -> bool:
            """Hold the call open like a slow query; False when the caller hung up meanwhile."""
            with server._lock:
                server.active += 1
                server.peak = max(server.peak, server.active)
            try:
                end = time.monotonic() + seconds
                self.connection.settimeout(0.05)
                while time.monotonic() < end:
                    try:
                        gone = self.connection.recv(1, socket.MSG_PEEK) == b""
                    except TimeoutError:
                        continue
                    except OSError:
                        gone = True
                    if gone:
                        with server._lock:
                            server.ended += 1
                        return False
                self.connection.settimeout(None)
                return True
            finally:
                with server._lock:
                    server.active -= 1

    return Handler


def serve(server: ToolServer) -> Iterator[str]:
    """Serve the double on an ephemeral port of 127.0.0.1; yields its MCP address."""
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(server))
    thread = threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
    finally:
        httpd.shutdown()
        httpd.server_close()
