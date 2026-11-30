"""Back channel, discovery and token checks against the issuer."""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from identity_double import ISSUER, UI, FakeClock, FakeIssuer

from papaia_data.identity.oidc import (
    MAX_RESPONSE,
    BackChannel,
    Identity,
    IdentityUnavailable,
    Provider,
    TokenRejected,
)


class _Handler(http.server.BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, dict[str, str], bytes]] = {}

    def do_GET(self) -> None:
        status, headers, body = self.routes.get(self.path, (404, {}, b"{}"))
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        return None


@pytest.fixture
def server() -> Iterator[str]:
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_document_is_fetched_from_the_internal_address(server: str) -> None:
    _Handler.routes = {"/realms/papaia/doc": (200, {}, b'{"a": 1}')}
    channel = BackChannel(ISSUER, f"{server}/realms/papaia")
    assert channel.get_json(f"{ISSUER}/doc") == {"a": 1}


def test_redirects_are_not_followed(server: str) -> None:
    _Handler.routes = {
        "/moved": (302, {"Location": "/target"}, b""),
        "/target": (200, {}, b'{"a": 1}'),
    }
    with pytest.raises(IdentityUnavailable):
        BackChannel(ISSUER, None).get_json(f"{server}/moved")


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, b"x" * (MAX_RESPONSE + 1)),
        (200, b"not json"),
        (200, b"[1, 2]"),
        (500, b"{}"),
    ],
)
def test_unexpected_answers_are_unavailable(server: str, status: int, body: bytes) -> None:
    _Handler.routes = {"/doc": (status, {}, body)}
    with pytest.raises(IdentityUnavailable):
        BackChannel(ISSUER, None).get_json(f"{server}/doc")


def test_unreachable_issuer_is_unavailable() -> None:
    with pytest.raises(IdentityUnavailable):
        BackChannel(ISSUER, None, timeout=0.5).get_json("http://127.0.0.1:9/doc")


def test_only_http_urls_are_fetched() -> None:
    with pytest.raises(IdentityUnavailable):
        BackChannel(ISSUER, None).get_json("file:///etc/passwd")


def _document(double: FakeIssuer, **changes: object) -> dict[str, Any]:
    document = {**double.discovery(), **changes}
    return {k: v for k, v in document.items() if v is not None}


@pytest.mark.parametrize(
    "changes",
    [
        {"issuer": "https://other.example.invalid/realms/papaia"},
        {"code_challenge_methods_supported": ["plain"]},
        {"token_endpoint_auth_methods_supported": ["client_secret_basic"]},
        {"token_endpoint": None},
        {"jwks_uri": "ftp://auth.example.invalid/certs"},
        {"authorization_endpoint": "https://auth.example.invalid/auth#x"},
    ],
)
def test_discovery_document_is_checked(issuer: FakeIssuer, changes: dict[str, object]) -> None:
    with pytest.raises(IdentityUnavailable):
        Provider.from_document(_document(issuer, **changes), ISSUER)


def test_discovery_without_end_session(issuer: FakeIssuer) -> None:
    provider = Provider.from_document(_document(issuer, end_session_endpoint=None), ISSUER)
    assert provider.end_session_endpoint is None


def test_discovery_is_read_again_after_five_minutes(
    identity: Identity, issuer: FakeIssuer, clock: FakeClock
) -> None:
    identity.provider()
    issuer.reachable = False
    identity.provider()  # cached
    clock.now += 300
    with pytest.raises(IdentityUnavailable):
        identity.provider()


def test_valid_token_passes(identity: Identity, issuer: FakeIssuer) -> None:
    claims = identity.verify(issuer.person_token())
    assert claims["azp"] == UI


def _forge(issuer: FakeIssuer, clock: FakeClock, **changes: Any) -> str:
    now = int(clock())
    claims = {"iss": ISSUER, "sub": "s", "iat": now, "exp": now + 300, **changes}
    return issuer.sign({k: v for k, v in claims.items() if v is not None})


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"iss": "https://other.example.invalid/realms/papaia"}, "issuer_mismatch"),
        ({"exp": 1_000}, "expired"),
        ({"iat": 1_900_000_000}, "not_yet_valid"),
        ({"nbf": 1_900_000_000}, "not_yet_valid"),
        ({"sub": None}, "invalid"),
    ],
)
def test_claims_are_checked(
    identity: Identity, issuer: FakeIssuer, clock: FakeClock, changes: dict[str, Any], reason: str
) -> None:
    with pytest.raises(TokenRejected, match=reason):
        identity.verify(_forge(issuer, clock, **changes))


def test_audience_is_checked_when_asked(
    identity: Identity, issuer: FakeIssuer, clock: FakeClock
) -> None:
    token = _forge(issuer, clock, aud="papaia-data")
    with pytest.raises(TokenRejected, match="audience_mismatch"):
        identity.verify(token, audience=UI)


def test_unsigned_and_symmetric_tokens_are_refused(
    identity: Identity, issuer: FakeIssuer, clock: FakeClock
) -> None:
    claims = {"iss": ISSUER, "sub": "s", "iat": int(clock()), "exp": int(clock()) + 60}
    unsigned = jwt.encode(claims, None, algorithm="none", headers={"kid": issuer.kid})
    with pytest.raises(TokenRejected, match="algorithm_mismatch"):
        identity.verify(unsigned)
    hmac = jwt.encode(claims, "k" * 32, algorithm="HS256", headers={"kid": issuer.kid})
    with pytest.raises(TokenRejected, match="algorithm_mismatch"):
        identity.verify(hmac)


def test_unknown_key_is_refused(identity: Identity, clock: FakeClock) -> None:
    other = ec.generate_private_key(ec.SECP256R1())
    token = jwt.encode(
        {"iss": ISSUER, "sub": "s", "iat": int(clock()), "exp": int(clock()) + 60},
        other,
        algorithm="ES256",
        headers={"kid": "unknown"},
    )
    with pytest.raises(TokenRejected, match="unknown_key"):
        identity.verify(token)


@pytest.mark.parametrize("token", [None, "", "a.b", "x" * 20_000, json.dumps({"a": 1})])
def test_malformed_tokens_are_refused(identity: Identity, token: object) -> None:
    with pytest.raises(TokenRejected):
        identity.verify(token)
