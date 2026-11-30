"""Exchange of the person's token for exactly one source audience (d&a 1.5).

Two clients exchange, never a third and never a service identity (RE-59, RE-96):

- `papaia-data-ui` (`SelfExchange`) exchanges only the access token of its own
  session (never a received token, never a token it got from an exchange) and
  only for the audiences of the realm policies `data-self` and
  `data-handover`: the tool servers of the first delivery and Studio's gateway.
- `papaia-data` (`ChainExchange`), the chain holder, exchanges only tokens it
  received from an upstream origin, only for the tool servers it declares as
  `downstream` (policy `data-chain`: `azp` of the subject token in
  `upstream_origins`, `aud` exactly `papaia-data`). The origin is the `azp` of
  the received token, never a header (RE-03a).

The identity service enforces the same; this side refuses earlier and sends no
request then. The exchange itself is the kit's client (architecture V-13): one
audience per token, issued token checked, cache per person and audience. An
exchanged token is used for at most `MAX_TOKEN_AGE` seconds (d&a 1.5 no. 3,
KE-12): after that it is exchanged again, so a revocation in the source applies
on the next call.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final

from papaia_kit.errors import ErrorClass, normalize_correlation_id
from papaia_kit.exchange import ExchangeClient, ExchangedToken, ExchangeError, PrivateKeyJwt

from papaia_data.identity import CHAIN_HOLDER, UI_CLIENT
from papaia_data.identity.oidc import Identity, IdentityUnavailable
from papaia_data.identity.signin import Session

# aud-mcp-* of the first delivery (data-self) and aud-papaia-studio (data-handover).
TOOL_SERVERS: Final = frozenset({"mcp-mssql", "mcp-paperless", "mcp-qdrant"})
HANDOVER: Final = "papaia-studio"
AUDIENCES: Final = TOOL_SERVERS | {HANDOVER}
MAX_TOKEN_AGE: Final = 60.0


class _AgedExchange:
    """The kit's client for one exchanging client, with the age limit of d&a 1.5 no. 3."""

    client_id: str = ""
    downstream: tuple[str, ...] = ()

    def __init__(
        self, *, identity: Identity, auth: PrivateKeyJwt, clock: Callable[[], float] = time.time
    ) -> None:
        self._identity = identity
        self._auth = auth
        self._clock = clock
        self._lock = threading.Lock()
        self._issued: dict[tuple[str, str], float] = {}
        self._client: ExchangeClient | None = None
        self._client_endpoint = ""

    def client(self) -> ExchangeClient:
        """The kit's client for the token endpoint the issuer names (after discovery)."""
        try:
            endpoint = self._identity.provider().token_endpoint
        except IdentityUnavailable:
            raise ExchangeError(
                ErrorClass.UPSTREAM_UNAVAILABLE,
                "issuer_unreachable",
                audience=None,
                correlation_id=normalize_correlation_id(None),
            ) from None
        with self._lock:
            if self._client is None or self._client_endpoint != endpoint:
                self._client = ExchangeClient(
                    token_endpoint=endpoint,
                    client_id=self.client_id,
                    auth=self._auth,
                    downstream=list(self.downstream),
                    transport=self._identity.channel,
                    clock=self._clock,
                )
                self._client_endpoint = endpoint
                self._issued.clear()
            return self._client

    def _exchange(
        self, subject_token: str, sub: str, audience: str, correlation_id: str | None
    ) -> ExchangedToken:
        client = self.client()
        key, now = (sub, audience), self._clock()
        with self._lock:
            issued = self._issued.get(key)
            if issued is not None and now - issued >= MAX_TOKEN_AGE:
                # The kit caches per person; dropping the person's entries is
                # the only way to make it ask again.
                client.forget(sub)
                self._issued = {k: v for k, v in self._issued.items() if k[0] != sub}
                issued = None
        token = client.exchange(subject_token, audience, correlation_id=correlation_id)
        with self._lock:
            if issued is None:
                self._issued[key] = now
        return token

    def forget(self, sub: str) -> None:
        """Drop the exchanged tokens of one person (sign-out, revocation)."""
        with self._lock:
            if self._client is not None:
                self._client.forget(sub)
            self._issued = {k: v for k, v in self._issued.items() if k[0] != sub}


def _refused(reason: str, correlation_id: str | None) -> ExchangeError:
    return ExchangeError(
        ErrorClass.FORBIDDEN_OR_NOT_FOUND,
        reason,
        audience=None,
        correlation_id=normalize_correlation_id(correlation_id),
    )


class SelfExchange(_AgedExchange):
    """Exchanges a session's own token for exactly one audience, in one hop."""

    # No downstream: papaia-data-ui never holds a chain, so the kit refuses
    # every received token before a request is sent.
    client_id = UI_CLIENT

    def exchange(
        self, session: Session, audience: str, *, correlation_id: str | None = None
    ) -> ExchangedToken:
        if not isinstance(session, Session):
            raise TypeError("the subject of the one hop is a session of Data's interface")
        if audience not in AUDIENCES:
            raise _refused("audience_not_paired", correlation_id)
        return self._exchange(session.access_token, session.sub, audience, correlation_id)


class ChainExchange(_AgedExchange):
    """Exchanges a token received from an upstream origin for one tool server (data-chain)."""

    client_id = CHAIN_HOLDER
    downstream = tuple(sorted(TOOL_SERVERS))

    def exchange(
        self, received_token: str, *, sub: str, audience: str, correlation_id: str | None = None
    ) -> ExchangedToken:
        """`received_token` has passed Data's check chain; `sub` is its verified subject."""
        if audience not in TOOL_SERVERS:
            raise _refused("chain_not_declared", correlation_id)
        return self._exchange(received_token, sub, audience, correlation_id)
