"""Back channel to the identity service: discovery, key set, token requests, token checks.

The browser reaches the issuer under its public address; inside the stack the
service reaches the same issuer under an internal one (DATA_IDENTITY_INTERNAL_URL).
Every back-channel URL that starts with the issuer is sent to the internal
address instead; the URLs themselves (and the audience of client assertions)
stay the public ones, as the identity service names them. No proxy of the
environment is used, no redirect is followed, answers are capped at 64 KiB.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

import jwt
from papaia_kit.authz import MAX_TOKEN_LENGTH, JwksCache
from papaia_kit.exchange import UrllibTransport

MAX_RESPONSE: Final = 64 * 1024
TIMEOUT: Final = 5.0
# Clock skew tolerated between Data and the identity service.
LEEWAY: Final = 30
# Longest lifetime (`exp - iat`) of a token Data accepts (DAT-27-A5, d&a 1.1).
MAX_TOKEN_LIFETIME: Final = 300
_MAX_URL = 2048
_OK = 200
# Discovery is read again after this many seconds (key rotation, new endpoints).
DISCOVERY_MAX_AGE: Final = 300.0


class IdentityUnavailable(RuntimeError):  # noqa: N818 - a state of the identity service
    """The identity service did not answer as expected; never carries a token."""


class TokenRejected(ValueError):  # noqa: N818 - outcome of a check, not a program error
    """A token did not pass the checks; the message is a fixed reason word."""


class Channel(Protocol):
    """Back channel to the issuer: JSON documents and form posts (the kit's `Transport`)."""

    def get_json(self, url: str) -> dict[str, Any]: ...

    def post_form(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class BackChannel:
    """HTTP to the identity service; also the kit's `Transport` for token requests."""

    def __init__(self, issuer: str, internal: str | None, *, timeout: float = TIMEOUT) -> None:
        self._issuer = issuer.rstrip("/")
        self._internal = internal.rstrip("/") if internal else None
        self._timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        self._post = UrllibTransport()

    def route(self, url: str) -> str:
        """The address a back-channel request for `url` is sent to."""
        if self._internal is not None and (
            url == self._issuer or url.startswith(self._issuer + "/")
        ):
            return self._internal + url[len(self._issuer) :]
        return url

    def get_json(self, url: str) -> dict[str, Any]:
        target = self.route(url)
        if urlsplit(target).scheme not in ("http", "https"):
            raise IdentityUnavailable("back-channel URL must use http or https")
        request = urllib.request.Request(target, headers={"Accept": "application/json"})  # noqa: S310 - scheme checked
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                status = response.status
                body = response.read(MAX_RESPONSE + 1)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise IdentityUnavailable("identity service not reachable") from exc
        if status != _OK or len(body) > MAX_RESPONSE:
            raise IdentityUnavailable("identity service answered unexpectedly")
        try:
            document = json.loads(body)
        except ValueError:
            raise IdentityUnavailable("identity service answered no JSON") from None
        if not isinstance(document, dict):
            raise IdentityUnavailable("identity service answered no JSON object")
        return document

    def post_form(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        return self._post.post_form(self.route(url), form, headers, timeout)


def _endpoint(document: Mapping[str, Any], name: str, *, required: bool = True) -> str | None:
    value = document.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or len(value) > _MAX_URL:
        raise IdentityUnavailable(f"discovery document: {name} missing")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.fragment:
        raise IdentityUnavailable(f"discovery document: {name} is not a URL")
    return value


@dataclass(frozen=True)
class Provider:
    """The endpoints of the issuer, as its discovery document names them."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    end_session_endpoint: str | None

    @classmethod
    def from_document(cls, document: Mapping[str, Any], issuer: str) -> Provider:
        if document.get("issuer") != issuer:
            raise IdentityUnavailable("discovery document names another issuer")
        methods = document.get("code_challenge_methods_supported")
        if not isinstance(methods, list) or "S256" not in methods:
            raise IdentityUnavailable("identity service does not offer PKCE S256")
        auth = document.get("token_endpoint_auth_methods_supported")
        if not isinstance(auth, list) or "private_key_jwt" not in auth:
            raise IdentityUnavailable("identity service does not offer private_key_jwt")
        return cls(
            issuer=issuer,
            authorization_endpoint=str(_endpoint(document, "authorization_endpoint")),
            token_endpoint=str(_endpoint(document, "token_endpoint")),
            jwks_uri=str(_endpoint(document, "jwks_uri")),
            end_session_endpoint=_endpoint(document, "end_session_endpoint", required=False),
        )


class Identity:
    """Discovery (cached) and the signing keys of one issuer."""

    def __init__(
        self,
        *,
        issuer: str,
        discovery_url: str,
        channel: Channel,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.issuer = issuer
        self.channel = channel
        self._discovery_url = discovery_url
        self._clock = clock
        self._lock = threading.Lock()
        self._provider: Provider | None = None
        self._loaded_at = 0.0
        self._keys = JwksCache(lambda: self.channel.get_json(self.provider().jwks_uri))

    @property
    def keys(self) -> JwksCache:
        """Signing keys of the issuer (shared with the check chain of received tokens)."""
        return self._keys

    def provider(self) -> Provider:
        """The issuer's endpoints; raises IdentityUnavailable without a valid document."""
        with self._lock:
            now = self._clock()
            if self._provider is None or now - self._loaded_at >= DISCOVERY_MAX_AGE:
                # discovery_url already is the internal address; route() keeps it.
                document = self.channel.get_json(self._discovery_url)
                self._provider = Provider.from_document(document, self.issuer)
                self._loaded_at = now
            return self._provider

    def verify(self, token: object, *, audience: str | None = None) -> dict[str, Any]:
        """Claims of a token the issuer signed; TokenRejected names the defect.

        Checks signature (RS256 or ES256, the key's own algorithm only), `iss`,
        `exp`, `iat`, a lifetime of at most `MAX_TOKEN_LIFETIME` and, when
        given, that `audience` is among `aud`.
        """
        if not isinstance(token, str) or not 0 < len(token) <= MAX_TOKEN_LENGTH:
            raise TokenRejected("malformed")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise TokenRejected("malformed") from None
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise TokenRejected("no_key_id")
        key = self._keys.key_for(kid)
        if key is None:
            raise TokenRejected("unknown_key")
        if header.get("alg") != key.algorithm_name:
            raise TokenRejected("algorithm_mismatch")
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=key.key,
                algorithms=[key.algorithm_name],
                issuer=self.issuer,
                audience=audience,
                options={
                    "require": ["exp", "iat", "iss", "sub"],
                    "verify_aud": audience is not None,
                    # Times are checked below against the service's clock.
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
        except jwt.InvalidAudienceError:
            raise TokenRejected("audience_mismatch") from None
        except jwt.InvalidIssuerError:
            raise TokenRejected("issuer_mismatch") from None
        except jwt.PyJWTError:
            raise TokenRejected("invalid") from None
        now = self._clock()
        exp, iat, nbf = claims.get("exp"), claims.get("iat"), claims.get("nbf", 0)
        if type(exp) is not int or type(iat) is not int or type(nbf) is not int:
            raise TokenRejected("invalid")
        if exp <= now - LEEWAY:
            raise TokenRejected("expired")
        if iat > now + LEEWAY or nbf > now + LEEWAY:
            raise TokenRejected("not_yet_valid")
        if exp - iat > MAX_TOKEN_LIFETIME:
            raise TokenRejected("lifetime")
        return claims
