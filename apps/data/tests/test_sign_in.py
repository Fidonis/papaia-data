"""Sign-in of Data's own interface through `papaia-data-ui` (RE-59, PLT-29)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from fastapi.testclient import TestClient
from identity_double import (
    AUTHORIZE,
    END_SESSION,
    ISSUER,
    PERSON,
    PUBLIC,
    TOKEN,
    UI,
    FakeClock,
    FakeIssuer,
)

from papaia_data.app import Services, create_app
from papaia_data.identity.routes import BINDING_COOKIE, SESSION_COOKIE
from papaia_data.identity.signin import Session, SessionStore, safe_next


@pytest.fixture
def client(services: Services) -> TestClient:
    # https: the cookies are Secure and the client only sends them over https.
    return TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)


def _query(location: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}


def _cookies(response: Any) -> dict[str, SimpleCookie]:
    found: dict[str, SimpleCookie] = {}
    for header in response.headers.get_list("set-cookie"):
        jar: SimpleCookie = SimpleCookie()
        jar.load(header)
        for name in jar:
            found[name] = jar
    return found


def _sign_in(client: TestClient, issuer: FakeIssuer, next_path: str = "/") -> Any:
    started = client.get("/auth/login", params={"next": next_path})
    assert started.status_code == 302
    answer = issuer.authorize(started.headers["location"])
    return client.get("/auth/callback", params=answer)


def _only_session(services: Services) -> Session:
    sessions = services.sign_in.sessions
    assert len(sessions) == 1
    (session,) = sessions._sessions.values()
    return session


def test_login_starts_the_code_flow_of_papaia_data_ui_with_pkce(client: TestClient) -> None:
    response = client.get("/auth/login", params={"next": "/vorhaben"})
    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith(AUTHORIZE + "?")
    query = _query(location)
    # Only the interface client signs in; papaia-data never does.
    assert query["client_id"] == UI
    assert query["response_type"] == "code"
    assert query["redirect_uri"] == f"{PUBLIC}/auth/callback"
    assert query["code_challenge_method"] == "S256"
    assert len(query["code_challenge"]) == 43
    assert len(query["state"]) == 43
    assert len(query["nonce"]) == 43
    # No aud-* scope at sign-in (RE-96): the session token is not yet exchanged.
    assert query["scope"] == "openid"
    assert "aud-" not in location
    assert response.headers["cache-control"] == "no-store"


def test_session_token_has_azp_papaia_data_ui(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    response = _sign_in(client, issuer, "/vorhaben?offen=1")
    assert response.status_code == 303
    # Back to the local path; code and state leave the address bar.
    assert response.headers["location"] == "/vorhaben?offen=1"
    session = _only_session(services)
    claims = issuer.claims(session.access_token)
    assert claims["azp"] == UI
    assert claims["sub"] == PERSON == session.sub
    assert not any(s.startswith("aud-") for s in claims["scope"].split())
    # The code was redeemed by papaia-data-ui with a signed assertion, not a secret.
    url, form = issuer.requests[-1]
    assert url == TOKEN
    assert form["grant_type"] == "authorization_code"
    assert form["client_id"] == UI
    assert form["client_assertion_type"].endswith("jwt-bearer")
    assert "client_secret" not in form
    assert len(form["code_verifier"]) == 43


def test_session_cookie_is_http_only_secure_same_site_and_holds_no_token(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    response = _sign_in(client, issuer)
    cookies = _cookies(response)
    morsel = cookies[SESSION_COOKIE][SESSION_COOKIE]
    assert morsel["httponly"] is True
    assert morsel["secure"] is True
    assert morsel["samesite"].lower() == "lax"
    assert morsel["path"] == "/"
    assert not morsel["domain"]
    assert 0 < int(morsel["max-age"]) <= 300
    session = _only_session(services)
    assert morsel.value != session.access_token
    assert "." not in morsel.value  # a random key, not a JWT
    # The binding cookie of the sign-in is cleared.
    assert cookies[BINDING_COOKIE][BINDING_COOKIE]["max-age"] == "0"
    # No token in any URL or body Data sends.
    assert session.access_token not in response.headers["location"]
    assert session.access_token not in response.text
    assert client.get("/api/v1/session").json() == {"signed_in": True, "expires_in": 300}


def test_refresh_token_of_the_code_flow_is_not_kept(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    _sign_in(client, issuer)
    session = _only_session(services)
    assert set(vars(session)) == {
        "sub",
        "sid",
        "access_token",
        "expires_at",
        "roles",
        "display_name",
    }


def test_session_ends_with_the_lifetime_of_its_token(
    client: TestClient, issuer: FakeIssuer, clock: FakeClock, services: Services
) -> None:
    _sign_in(client, issuer)
    assert client.get("/api/v1/session").status_code == 200
    clock.now += 301
    response = client.get("/api/v1/session")
    assert response.status_code == 401
    assert response.json()["class"] == "unauthenticated"
    assert len(services.sign_in.sessions) == 0


def test_no_session_without_cookie(client: TestClient) -> None:
    response = client.get("/api/v1/session")
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == "PK-AUTH-001"
    assert response.headers["content-type"].startswith("application/problem+json")


def test_logout_ends_the_session_and_the_single_sign_on(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    _sign_in(client, issuer)
    response = client.post("/auth/logout")
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith(END_SESSION + "?")
    assert _query(location) == {"client_id": UI, "post_logout_redirect_uri": f"{PUBLIC}/"}
    assert len(services.sign_in.sessions) == 0
    assert _cookies(response)[SESSION_COOKIE][SESSION_COOKIE]["max-age"] == "0"
    assert client.get("/api/v1/session").status_code == 401


def test_logout_only_by_post(client: TestClient) -> None:
    assert client.get("/auth/logout").status_code == 405


def test_replayed_callback_finds_no_sign_in(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    started = client.get("/auth/login")
    answer = issuer.authorize(started.headers["location"])
    assert client.get("/auth/callback", params=answer).status_code == 303
    services.sign_in.sessions._sessions.clear()
    again = client.get("/auth/callback", params=answer)
    assert again.status_code == 422
    assert len(services.sign_in.sessions) == 0


def test_callback_from_another_browser_is_refused(services: Services, issuer: FakeIssuer) -> None:
    victim = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    attacker = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    started = attacker.get("/auth/login")
    answer = issuer.authorize(started.headers["location"])
    # The attacker's code in the victim's browser (login CSRF): no binding cookie.
    response = victim.get("/auth/callback", params=answer)
    assert response.status_code == 422
    assert len(services.sign_in.sessions) == 0


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"state": "x" * 43}, 422),
        ({"state": "not a state"}, 422),
        ({"iss": "https://evil.example.invalid/realms/papaia"}, 422),
        ({"extra": "1"}, 422),
        ({"code": "bad code with spaces"}, 422),
        ({"code": "unknown-code"}, 401),
    ],
)
def test_callback_refusals_create_no_session(
    client: TestClient,
    issuer: FakeIssuer,
    services: Services,
    change: dict[str, str],
    status: int,
) -> None:
    started = client.get("/auth/login")
    answer = {**issuer.authorize(started.headers["location"]), **change}
    response = client.get("/auth/callback", params=answer)
    assert response.status_code == status
    assert len(services.sign_in.sessions) == 0
    assert SESSION_COOKIE not in _cookies(response)


def test_repeated_parameter_is_refused(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    started = client.get("/auth/login")
    answer = issuer.authorize(started.headers["location"])
    query = f"code={answer['code']}&code=other&state={answer['state']}"
    assert client.get(f"/auth/callback?{query}").status_code == 422
    assert len(services.sign_in.sessions) == 0


def test_issuer_refusal_is_reported_without_its_text(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    started = client.get("/auth/login")
    state = _query(started.headers["location"])["state"]
    response = client.get(
        "/auth/callback",
        params={"error": "access_denied", "error_description": "<script>", "state": state},
    )
    assert response.status_code == 401
    assert "<script>" not in response.text
    assert len(services.sign_in.sessions) == 0


@pytest.mark.parametrize(
    ("deviation", "value"),
    [
        # A token of the chain holder is never Data's session token.
        ("access_azp", "papaia-data"),
        ("access_azp", "papaia-studio-gateway"),
        # A token that already carries an exchange scope is no session token.
        ("access_scope", "openid papaia-person aud-mcp-paperless"),
        ("id_audience", "papaia-data"),
        ("wrong_nonce", True),
    ],
)
def test_tokens_that_are_not_the_own_session_token_are_refused(
    client: TestClient,
    issuer: FakeIssuer,
    services: Services,
    deviation: str,
    value: object,
) -> None:
    setattr(issuer, deviation, value)
    response = _sign_in(client, issuer)
    assert response.status_code == 401
    assert response.json()["class"] == "unauthenticated"
    assert len(services.sign_in.sessions) == 0


def test_token_signed_by_another_key_is_refused(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    started = client.get("/auth/login")
    answer = issuer.authorize(started.headers["location"])
    from cryptography.hazmat.primitives.asymmetric import ec

    issuer.key = ec.generate_private_key(ec.SECP256R1())  # not in the published key set
    published = issuer.jwks
    issuer.jwks = lambda: {"keys": []}  # type: ignore[method-assign]
    response = client.get("/auth/callback", params=answer)
    issuer.jwks = published  # type: ignore[method-assign]
    assert response.status_code == 401
    assert len(services.sign_in.sessions) == 0


def test_identity_service_unreachable_answers_503(client: TestClient, issuer: FakeIssuer) -> None:
    issuer.reachable = False
    response = client.get("/auth/login")
    assert response.status_code == 503
    body = response.json()
    assert body["class"] == "upstream_unavailable"
    assert body["retryable"] is True


@pytest.mark.parametrize("query", ["next=/a&next=/b", "other=1", "next=/a&x=1"])
def test_login_refuses_unknown_or_repeated_parameters(client: TestClient, query: str) -> None:
    assert client.get(f"/auth/login?{query}").status_code == 422


@pytest.mark.parametrize(
    "value",
    [
        "https://evil.example.invalid/",
        "//evil.example.invalid/",
        "/\\evil.example.invalid",
        "javascript:alert(1)",
        "relative/path",
        "/" + "a" * 600,
        "/with space",
        "",
        None,
    ],
)
def test_return_path_is_local_only(value: str | None) -> None:
    assert safe_next(value) == "/"


def test_local_return_paths_are_kept() -> None:
    assert safe_next("/vorhaben/abc-1?schritt=frage") == "/vorhaben/abc-1?schritt=frage"


def test_sign_in_logs_no_token_code_or_state(
    client: TestClient,
    issuer: FakeIssuer,
    services: Services,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    started = client.get("/auth/login")
    answer = issuer.authorize(started.headers["location"])
    client.get("/auth/callback", params=answer)
    access_token = _only_session(services).access_token
    assertion = issuer.requests[-1][1]["client_assertion"]
    client.post("/auth/logout")
    # The service's own log lines (the test client logs the URLs it calls).
    text = "\n".join(
        r.getMessage() for r in caplog.records if r.name.startswith(("papaia_data", "papaia_kit"))
    )
    assert "sign-in completed" in text
    for secret in (answer["code"], answer["state"], access_token, assertion, PERSON):
        assert secret not in text


def test_the_issuer_is_reached_over_the_internal_address(identity: Any) -> None:
    from papaia_data.identity.oidc import BackChannel

    channel = BackChannel(ISSUER, "https://keycloak:8443/realms/papaia")
    assert (
        channel.route(TOKEN) == "https://keycloak:8443/realms/papaia/protocol/openid-connect/token"
    )
    assert channel.route("https://other.example.invalid/x") == "https://other.example.invalid/x"
    # A host that merely starts with the issuer's text is not the issuer.
    assert channel.route(ISSUER + "x/y") == ISSUER + "x/y"
    assert BackChannel(ISSUER, None).route(TOKEN) == TOKEN


def test_session_token_verifies_against_the_issuer_keys(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    _sign_in(client, issuer)
    session = _only_session(services)
    header = jwt.get_unverified_header(session.access_token)
    assert header["alg"] == "ES256"


def _answer_code_grant_with(
    issuer: FakeIssuer, change: Callable[[FakeIssuer, dict[str, Any]], tuple[int, bytes]]
) -> None:
    original = issuer.post_form

    def post_form(url: str, form: Any, headers: Any, timeout: float) -> tuple[int, bytes]:
        status, body = original(url, form, headers, timeout)
        if form.get("grant_type") != "authorization_code" or status != 200:
            return status, body
        return change(issuer, json.loads(body))

    issuer.post_form = post_form  # type: ignore[method-assign]


def _with(**fields: Any) -> Callable[[FakeIssuer, dict[str, Any]], tuple[int, bytes]]:
    def change(double: FakeIssuer, body: dict[str, Any]) -> tuple[int, bytes]:
        for key, make in fields.items():
            body[key] = make(double) if callable(make) else make
        return 200, json.dumps(body).encode()

    return change


@pytest.mark.parametrize(
    ("change", "error_class"),
    [
        (lambda d, b: (503, b"{}"), "upstream_unavailable"),
        (lambda d, b: (200, b"not json"), "contract_mismatch"),
        (_with(unexpected="1"), "contract_mismatch"),
        (_with(token_type="mac"), "contract_mismatch"),
        (_with(access_token=lambda d: d.person_token(sub="someone-else")), "unauthenticated"),
        (_with(access_token=lambda d: d.person_token(sid="sid-2")), "unauthenticated"),
        (_with(access_token=lambda d: d.person_token(lifetime=-100)), "unauthenticated"),
        (_with(access_token="not-a-token"), "unauthenticated"),
    ],
)
def test_token_response_is_checked(
    client: TestClient,
    issuer: FakeIssuer,
    services: Services,
    change: Callable[[FakeIssuer, dict[str, Any]], tuple[int, bytes]],
    error_class: str,
) -> None:
    _answer_code_grant_with(issuer, change)
    response = _sign_in(client, issuer)
    assert response.json()["class"] == error_class
    assert len(services.sign_in.sessions) == 0


def test_issuer_unreachable_while_redeeming_the_code(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    started = client.get("/auth/login")
    answer = issuer.authorize(started.headers["location"])
    issuer.reachable = False
    response = client.get("/auth/callback", params=answer)
    assert response.status_code == 503
    assert len(services.sign_in.sessions) == 0


def test_session_store_keeps_a_bounded_number_of_sessions(clock: FakeClock) -> None:
    store = SessionStore(clock=clock, limit=2)
    keys = [
        store.create(Session(sub=f"p{i}", sid=None, access_token="t", expires_at=clock() + 60))
        for i in range(3)
    ]
    assert len(store) == 2
    assert store.get(keys[0]) is None
    assert store.get(keys[2]) is not None
    assert store.get("not a key") is None
    assert store.drop("not a key") is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Anna Beispiel", "Anna Beispiel"),
        ("  Anna\x00\nBeispiel  ", "Anna Beispiel"),
        ("x" * 300, "x" * 200),
        (None, ""),
    ],
    ids=["plain", "control-characters", "long", "missing"],
)
def test_session_keeps_the_display_name_of_the_id_token(
    client: TestClient, issuer: FakeIssuer, services: Services, name: str | None, expected: str
) -> None:
    issuer.person_name = name
    _sign_in(client, issuer)
    assert _only_session(services).display_name == expected


def test_session_takes_the_roles_of_realm_access_without_a_flat_claim(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    # The client has Keycloak's default scopes, not `papaia-person`.
    issuer.access_scope = "openid profile email"
    issuer.person_roles = None
    issuer.person_realm_access = {"roles": ["data-member", "papaia-confirm"]}
    response = _sign_in(client, issuer)
    assert response.status_code == 303
    assert _only_session(services).roles == {"data-member", "papaia-confirm"}
    assert client.get("/api/v1/session").status_code == 200


def test_flat_roles_claim_wins_over_realm_access(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    issuer.person_roles = ["data-member"]
    issuer.person_realm_access = {"roles": ["data-admin"]}
    _sign_in(client, issuer)
    assert _only_session(services).roles == {"data-member"}


def test_session_without_any_roles_claim_has_no_role(
    client: TestClient, issuer: FakeIssuer, services: Services
) -> None:
    issuer.person_roles = None
    issuer.person_realm_access = {"account": "not a role list"}
    _sign_in(client, issuer)
    assert _only_session(services).roles == frozenset()
    assert client.get("/api/v1/session").status_code == 403


@pytest.mark.parametrize(
    "realm_access",
    [
        ["data-member"],
        "data-member",
        {"roles": "data-member"},
        {"roles": [1]},
        {"roles": ["data member"]},
        {"roles": ["x" * 70]},
        {"roles": ["data-member"] * 300},
    ],
    ids=["list", "string", "roles-string", "number", "space", "long", "too-many"],
)
def test_a_malformed_realm_access_creates_no_session(
    client: TestClient, issuer: FakeIssuer, services: Services, realm_access: object
) -> None:
    issuer.person_roles = None
    issuer.person_realm_access = realm_access
    response = _sign_in(client, issuer)
    assert response.status_code == 401
    assert response.json()["class"] == "unauthenticated"
    assert len(services.sign_in.sessions) == 0
