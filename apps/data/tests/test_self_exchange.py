"""One-hop exchange of the interface's session token; the chain holder never takes it.

security 1.5 no. 2-3, RE-59, RE-96, PLT-59.
"""

from __future__ import annotations

import base64
from typing import Any

import pytest
from identity_double import (
    ACCESS,
    EXCHANGE,
    HOLDER,
    HOLDER_SECRET,
    PERSON,
    STUDIO,
    TOKEN,
    UI,
    FakeClock,
    FakeIssuer,
)
from papaia_kit.exchange import ClientSecret, ExchangeClient, ExchangeError

from papaia_data.app import Services
from papaia_data.identity.exchange import AUDIENCES, MAX_TOKEN_AGE, SelfExchange
from papaia_data.identity.signin import Session


def _session(issuer: FakeIssuer, token: str | None = None) -> Session:
    access = token or issuer.person_token()
    claims = issuer.claims(access)
    return Session(
        sub=claims["sub"], sid=claims.get("sid"), access_token=access, expires_at=claims["exp"]
    )


def _exchanges(issuer: FakeIssuer) -> list[dict[str, str]]:
    return [form for _, form in issuer.requests if form.get("grant_type") == EXCHANGE]


@pytest.mark.parametrize("audience", sorted(AUDIENCES))
def test_session_token_is_exchanged_in_one_hop(
    services: Services, issuer: FakeIssuer, audience: str
) -> None:
    session = _session(issuer)
    token = services.exchange.exchange(session, audience)
    claims = issuer.claims(token.access_token)
    assert claims["aud"] == audience
    assert claims["azp"] == UI
    assert claims["sub"] == PERSON
    # Origin is the azp: Data's own interface, no chain.
    assert token.origin_azp is None
    (form,) = _exchanges(issuer)
    assert form["client_id"] == UI
    assert form["audience"] == audience
    assert form["scope"] == f"aud-{audience}"
    assert form["subject_token"] == session.access_token
    assert form["subject_token_type"] == ACCESS


@pytest.mark.parametrize(
    "audience", ["flow", "papaia-data", "mcp-wiki", "mcp-knowledge-map", "papaia-data-ui"]
)
def test_audience_outside_the_pairings_is_refused_without_a_request(
    services: Services, issuer: FakeIssuer, audience: str
) -> None:
    with pytest.raises(ExchangeError) as refused:
        services.exchange.exchange(_session(issuer), audience)
    assert refused.value.reason == "audience_not_paired"
    assert _exchanges(issuer) == []


def test_exchanged_token_is_not_exchanged_again(services: Services, issuer: FakeIssuer) -> None:
    exchanged = services.exchange.exchange(_session(issuer), "mcp-paperless")
    with pytest.raises(ExchangeError) as refused:
        services.exchange.exchange(_session(issuer, exchanged.access_token), "mcp-qdrant")
    # data-self: only a token without an aud-* scope is a subject: one hop.
    assert refused.value.reason == "exchange_refused"
    assert len(_exchanges(issuer)) == 2


def test_received_studio_token_is_never_exchanged_by_the_interface(
    services: Services, issuer: FakeIssuer
) -> None:
    received = issuer.person_token(azp=STUDIO, aud=HOLDER)
    with pytest.raises(ExchangeError) as refused:
        services.exchange.exchange(_session(issuer, received), "mcp-paperless")
    assert refused.value.reason == "chain_not_declared"
    assert _exchanges(issuer) == []


def _holder(issuer: FakeIssuer, clock: FakeClock) -> ExchangeClient:
    return ExchangeClient(
        token_endpoint=TOKEN,
        client_id=HOLDER,
        auth=ClientSecret(HOLDER_SECRET),
        downstream=["mcp-paperless", "mcp-qdrant", "mcp-mssql"],
        transport=issuer,
        clock=clock,
    )


def test_session_token_of_the_interface_is_not_a_chain_subject_for_papaia_data(
    services: Services, issuer: FakeIssuer, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    session = _session(issuer)
    holder = _holder(issuer, clock)
    with pytest.raises(ExchangeError) as refused:
        holder.exchange(session.access_token, "mcp-paperless")
    # Refused before a request: the token is not one for papaia-data.
    assert refused.value.reason == "subject_audience_mismatch"
    assert _exchanges(issuer) == []


def _raw_exchange(issuer: FakeIssuer, subject: str, audience: str) -> tuple[int, Any]:
    basic = base64.b64encode(f"{HOLDER}:{HOLDER_SECRET}".encode()).decode()
    return issuer.post_form(
        TOKEN,
        {
            "grant_type": EXCHANGE,
            "subject_token": subject,
            "subject_token_type": ACCESS,
            "requested_token_type": ACCESS,
            "audience": audience,
            "scope": f"aud-{audience}",
        },
        {"Authorization": f"Basic {basic}"},
        5.0,
    )


def test_re_exchange_through_papaia_data_is_refused_by_the_identity_service(
    services: Services, issuer: FakeIssuer
) -> None:
    session = _session(issuer)
    # Sent past the kit's own check: data-chain admits only upstream origins.
    status, body = _raw_exchange(issuer, session.access_token, "mcp-paperless")
    assert status == 400
    assert b"access_denied" in body
    exchanged = services.exchange.exchange(session, "mcp-paperless")
    status, body = _raw_exchange(issuer, exchanged.access_token, "mcp-qdrant")
    assert status == 400
    # The chain from Studio itself still works: the refusal is about the origin.
    status, _ = _raw_exchange(issuer, issuer.person_token(azp=STUDIO, aud=HOLDER), "mcp-qdrant")
    assert status == 200


def test_exchanged_token_is_used_at_most_sixty_seconds(
    services: Services, issuer: FakeIssuer, clock: FakeClock
) -> None:
    session = _session(issuer)
    first = services.exchange.exchange(session, "mcp-paperless")
    clock.now += MAX_TOKEN_AGE - 1
    assert services.exchange.exchange(session, "mcp-paperless").access_token == first.access_token
    assert len(_exchanges(issuer)) == 1
    clock.now += 2
    services.exchange.exchange(session, "mcp-paperless")
    assert len(_exchanges(issuer)) == 2


def test_forget_drops_the_exchanged_tokens_of_a_person(
    services: Services, issuer: FakeIssuer
) -> None:
    session = _session(issuer)
    services.exchange.exchange(session, "mcp-paperless")
    services.exchange.forget(session.sub)
    services.exchange.exchange(session, "mcp-paperless")
    assert len(_exchanges(issuer)) == 2


def test_sign_out_drops_the_exchanged_tokens(services: Services, issuer: FakeIssuer) -> None:
    from fastapi.testclient import TestClient
    from identity_double import PUBLIC

    from papaia_data.app import create_app

    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    started = client.get("/auth/login")
    client.get("/auth/callback", params=issuer.authorize(started.headers["location"]))
    (session,) = services.sign_in.sessions._sessions.values()
    services.exchange.exchange(session, "mcp-paperless")
    client.post("/auth/logout")
    services.exchange.exchange(session, "mcp-paperless")
    assert len(_exchanges(issuer)) == 2


def test_identity_service_unreachable(services: Services, issuer: FakeIssuer) -> None:
    issuer.reachable = False
    with pytest.raises(ExchangeError) as refused:
        services.exchange.exchange(_session(issuer), "mcp-paperless")
    assert refused.value.error_class == "upstream_unavailable"


def test_only_a_session_is_a_subject(services: Services, issuer: FakeIssuer) -> None:
    with pytest.raises(TypeError):
        services.exchange.exchange(issuer.person_token(), "mcp-paperless")  # type: ignore[arg-type]


def test_tokens_never_reach_the_log(
    services: Services, issuer: FakeIssuer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    session = _session(issuer)
    token = services.exchange.exchange(session, "papaia-studio")
    assert session.access_token not in caplog.text
    assert token.access_token not in caplog.text
    assert session.access_token not in repr(session)
    assert isinstance(services.exchange, SelfExchange)
