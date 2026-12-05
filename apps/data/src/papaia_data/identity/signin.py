"""Code flow of `papaia-data-ui` (PKCE S256) and the server-side session.

The session lives in the working memory of the service only (d&a 1.1): the
browser holds a random key in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie,
never a token. A session ends when its access token expires (at most 300 s);
the next sign-in then runs silently over the single sign-on session of the
identity service. So a sign-out in any module reaches Data within the token
lifetime (PLT-29-A1). The refresh token of the code flow is discarded.

`papaia-data` never appears here: only `papaia-data-ui` signs persons in.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urlencode

from papaia_kit.errors import ErrorClass
from papaia_kit.exchange import PrivateKeyJwt

from papaia_data.identity import UI_CLIENT
from papaia_data.identity.oidc import Identity, IdentityUnavailable, Provider, TokenRejected

log = logging.getLogger("papaia_data.identity")

# A started sign-in must come back within this time.
PENDING_LIFETIME: Final = 600.0
MAX_PENDING: Final = 10_000
MAX_SESSIONS: Final = 10_000
# Scopes asked at sign-in: no `aud-*` scope (RE-96); the rest comes from the
# default scopes of the client.
SIGN_IN_SCOPE: Final = "openid"
MAX_NEXT: Final = 512
# Realm roles in the flat `roles` claim (PLT-14-A3, scope `papaia-person`), else
# in `realm_access.roles` (Keycloak's scope `roles`) of the session token only;
# more is a malformed token.
MAX_ROLES: Final = 256
MAX_DISPLAY_NAME: Final = 200
_ROLE = re.compile(r"[a-z][a-z0-9-]{0,62}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_KEY = re.compile(r"[A-Za-z0-9_-]{43}")
_CODE = re.compile(r"[\x21-\x7e]{1,2048}")
_NEXT = re.compile(r"/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]*")
_AUD_SCOPE = re.compile(r"(^| )aud-")
_CALLBACK_OK = frozenset({"code", "state", "session_state", "iss"})
_CALLBACK_ERROR = frozenset({"error", "error_description", "error_uri", "state", "iss"})
_TOKEN_FIELDS = frozenset(
    {
        "access_token",
        "id_token",
        "refresh_token",
        "token_type",
        "expires_in",
        "refresh_expires_in",
        "scope",
        "session_state",
        "not-before-policy",
    }
)
_OK = 200
_REQUEST_TIMEOUT = 10.0


class SignInError(Exception):
    """A sign-in that did not produce a session; `reason` is a fixed word."""

    def __init__(self, error_class: ErrorClass, reason: str) -> None:
        super().__init__(reason)
        self.error_class = error_class
        self.reason = reason


def _random_key() -> str:
    return secrets.token_urlsafe(32)


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def safe_next(value: str | None) -> str:
    """A local path to return to after sign-in; anything else becomes `/`."""
    if (
        not value
        or len(value) > MAX_NEXT
        or not _NEXT.fullmatch(value)
        or value.startswith("//")
        or "\\" in value
    ):
        return "/"
    return value


@dataclass(frozen=True)
class _Pending:
    verifier: str = field(repr=False)
    nonce: str = field(repr=False)
    binding: bytes = field(repr=False)
    next_path: str
    expires_at: float


@dataclass(frozen=True)
class Session:
    """A signed-in person. The access token is the subject of the one-hop exchange.

    `roles` are the realm roles of the verified access token; the rights check
    (`papaia_data.authz`) reads them on every request of the session.
    """

    sub: str
    sid: str | None
    access_token: str = field(repr=False)
    expires_at: float
    roles: frozenset[str] = frozenset()
    # Name shown in the frame: `name` or `preferred_username` of the ID token,
    # one line of at most 200 characters; empty when the token has neither.
    display_name: str = ""


class SessionStore:
    """Sessions in working memory, by the SHA-256 of the cookie value."""

    def __init__(self, clock: Callable[[], float] = time.time, limit: int = MAX_SESSIONS) -> None:
        self._clock = clock
        self._limit = limit
        self._lock = threading.Lock()
        self._sessions: dict[bytes, Session] = {}

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)

    def create(self, session: Session) -> str:
        key = _random_key()
        with self._lock:
            now = self._clock()
            if len(self._sessions) >= self._limit:
                for digest in [d for d, s in self._sessions.items() if s.expires_at <= now]:
                    del self._sessions[digest]
            while len(self._sessions) >= self._limit:
                del self._sessions[next(iter(self._sessions))]
            self._sessions[_digest(key)] = session
        return key

    def get(self, key: str | None) -> Session | None:
        if key is None or not _KEY.fullmatch(key):
            return None
        digest = _digest(key)
        with self._lock:
            session = self._sessions.get(digest)
            if session is not None and session.expires_at <= self._clock():
                del self._sessions[digest]
                return None
            return session

    def drop(self, key: str | None) -> Session | None:
        if key is None or not _KEY.fullmatch(key):
            return None
        with self._lock:
            return self._sessions.pop(_digest(key), None)


class SignIn:
    """Starts and finishes the code flow of `papaia-data-ui`."""

    def __init__(
        self,
        *,
        identity: Identity,
        auth: PrivateKeyJwt,
        redirect_uri: str,
        post_logout_uri: str,
        sessions: SessionStore,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.identity = identity
        self._auth = auth
        self._redirect_uri = redirect_uri
        self._post_logout_uri = post_logout_uri
        self.sessions = sessions
        self._clock = clock
        self._lock = threading.Lock()
        self._pending: dict[str, _Pending] = {}

    def now(self) -> float:
        return self._clock()

    def start(self, next_path: str | None) -> tuple[str, str]:
        """(authorization URL, binding cookie value) for a new sign-in."""
        provider = self._provider()
        state, nonce, verifier, binding = (_random_key() for _ in range(4))
        now = self._clock()
        with self._lock:
            for key in [k for k, p in self._pending.items() if p.expires_at <= now]:
                del self._pending[key]
            while len(self._pending) >= MAX_PENDING:
                del self._pending[next(iter(self._pending))]
            self._pending[state] = _Pending(
                verifier, nonce, _digest(binding), safe_next(next_path), now + PENDING_LIFETIME
            )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": UI_CLIENT,
                "redirect_uri": self._redirect_uri,
                "scope": SIGN_IN_SCOPE,
                "state": state,
                "nonce": nonce,
                "code_challenge": _challenge(verifier),
                "code_challenge_method": "S256",
            }
        )
        return f"{provider.authorization_endpoint}?{query}", binding

    def finish(
        self, query: Mapping[str, str], binding: str | None, *, correlation_id: str
    ) -> tuple[str, str]:
        """(session cookie value, path to return to) for the callback of the issuer."""
        keys = set(query)
        state = query.get("state")
        pending = self._take(state, binding)
        if "iss" in query and query["iss"] != self.identity.issuer:
            raise SignInError(ErrorClass.INVALID_INPUT, "issuer_mismatch")
        if "error" in query:
            if not keys <= _CALLBACK_ERROR:
                raise SignInError(ErrorClass.INVALID_INPUT, "unknown_parameter")
            # The issuer's text is not passed on; only that it refused.
            raise SignInError(ErrorClass.UNAUTHENTICATED, "sign_in_refused")
        if not keys <= _CALLBACK_OK or "code" not in query:
            raise SignInError(ErrorClass.INVALID_INPUT, "unknown_parameter")
        code = query["code"]
        if not _CODE.fullmatch(code):
            raise SignInError(ErrorClass.INVALID_INPUT, "malformed_code")
        tokens = self._redeem(code, pending.verifier, correlation_id)
        session = self._session(tokens, pending.nonce)
        key = self.sessions.create(session)
        log.info("sign-in completed: client=%s correlation_id=%s", UI_CLIENT, correlation_id)
        return key, pending.next_path

    def end(self, key: str | None, *, correlation_id: str) -> tuple[Session | None, str]:
        """Drop the session: (the dropped session, URL that ends the single sign-on too)."""
        session = self.sessions.drop(key)
        if session is not None:
            log.info("sign-out: client=%s correlation_id=%s", UI_CLIENT, correlation_id)
        try:
            endpoint = self._provider().end_session_endpoint
        except SignInError:
            endpoint = None
        if endpoint is None:
            return session, self._post_logout_uri
        query = urlencode(
            {"client_id": UI_CLIENT, "post_logout_redirect_uri": self._post_logout_uri}
        )
        return session, f"{endpoint}?{query}"

    def _provider(self) -> Provider:
        try:
            return self.identity.provider()
        except IdentityUnavailable:
            raise SignInError(ErrorClass.UPSTREAM_UNAVAILABLE, "identity_unavailable") from None

    def _take(self, state: str | None, binding: str | None) -> _Pending:
        if state is None or not _KEY.fullmatch(state):
            raise SignInError(ErrorClass.INVALID_INPUT, "unknown_state")
        with self._lock:
            # Single use: a replayed callback finds nothing.
            pending = self._pending.pop(state, None)
        if pending is None or pending.expires_at <= self._clock():
            raise SignInError(ErrorClass.INVALID_INPUT, "unknown_state")
        # The browser that started the sign-in must finish it (login CSRF).
        if binding is None or not secrets.compare_digest(_digest(binding), pending.binding):
            raise SignInError(ErrorClass.INVALID_INPUT, "binding_mismatch")
        return pending

    def _redeem(self, code: str, verifier: str, correlation_id: str) -> dict[str, Any]:
        provider = self._provider()
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._redirect_uri,
            "code_verifier": verifier,
        }
        headers = {"Accept": "application/json", "X-Papaia-Correlation-Id": correlation_id}
        self._auth.apply(UI_CLIENT, provider.token_endpoint, self._clock(), form, headers)
        try:
            status, body = self.identity.channel.post_form(
                provider.token_endpoint, form, headers, _REQUEST_TIMEOUT
            )
        except (OSError, ValueError):
            raise SignInError(ErrorClass.UPSTREAM_UNAVAILABLE, "identity_unavailable") from None
        if status >= 500:  # noqa: PLR2004 - server error class
            raise SignInError(ErrorClass.UPSTREAM_UNAVAILABLE, "identity_unavailable")
        if status != _OK:
            raise SignInError(ErrorClass.UNAUTHENTICATED, "code_refused")
        try:
            response = json.loads(body)
        except ValueError:
            raise SignInError(ErrorClass.CONTRACT_MISMATCH, "response_not_json") from None
        if not isinstance(response, dict) or not response.keys() <= _TOKEN_FIELDS:
            raise SignInError(ErrorClass.CONTRACT_MISMATCH, "unexpected_response")
        token_type = response.get("token_type")
        if not isinstance(token_type, str) or token_type.lower() != "bearer":
            raise SignInError(ErrorClass.CONTRACT_MISMATCH, "token_type_not_bearer")
        # The refresh token is dropped here and never kept (see module doc).
        response.pop("refresh_token", None)
        return response

    def _session(self, tokens: Mapping[str, Any], nonce: str) -> Session:
        try:
            id_claims = self.identity.verify(tokens.get("id_token"), audience=UI_CLIENT)
            access = tokens.get("access_token")
            claims = self.identity.verify(access)
        except TokenRejected as rejected:
            raise SignInError(ErrorClass.UNAUTHENTICATED, f"token_{rejected}") from None
        except IdentityUnavailable:
            raise SignInError(ErrorClass.UPSTREAM_UNAVAILABLE, "identity_unavailable") from None
        nonce_claim = id_claims.get("nonce")
        if not isinstance(nonce_claim, str) or not secrets.compare_digest(nonce_claim, nonce):
            raise SignInError(ErrorClass.UNAUTHENTICATED, "nonce_mismatch")
        azp, aud = id_claims.get("azp"), id_claims.get("aud")
        several = isinstance(aud, list) and len(aud) > 1
        if (azp is not None and azp != UI_CLIENT) or (several and azp is None):
            raise SignInError(ErrorClass.UNAUTHENTICATED, "id_token_azp_mismatch")
        # The session token must be the own token of papaia-data-ui: the realm
        # policy data-self admits nothing else as subject of the one hop.
        if claims.get("azp") != UI_CLIENT:
            raise SignInError(ErrorClass.UNAUTHENTICATED, "access_token_azp_mismatch")
        if str(claims.get("typ", "Bearer")).lower() != "bearer":
            raise SignInError(ErrorClass.UNAUTHENTICATED, "access_token_type")
        scope = claims.get("scope", "")
        if not isinstance(scope, str) or _AUD_SCOPE.search(scope):
            raise SignInError(ErrorClass.UNAUTHENTICATED, "access_token_carries_exchange_scope")
        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub or sub != id_claims.get("sub"):
            raise SignInError(ErrorClass.UNAUTHENTICATED, "subject_mismatch")
        sid = claims.get("sid")
        if sid is not None and (not isinstance(sid, str) or sid != id_claims.get("sid", sid)):
            raise SignInError(ErrorClass.UNAUTHENTICATED, "session_mismatch")
        exp = claims.get("exp")
        if type(exp) is not int or exp <= self._clock():
            raise SignInError(ErrorClass.UNAUTHENTICATED, "token_expired")
        roles = _session_roles(claims)
        assert isinstance(access, str)  # noqa: S101 - verified above
        return Session(
            sub=sub,
            sid=sid,
            access_token=access,
            expires_at=float(exp),
            roles=roles,
            display_name=_display_name(id_claims),
        )


def _display_name(claims: Mapping[str, Any]) -> str:
    """`name`, else `preferred_username`, as one line; empty when neither is a string."""
    for claim in ("name", "preferred_username"):
        value = claims.get(claim)
        if isinstance(value, str):
            cleaned = _CONTROL.sub(" ", value).strip()[:MAX_DISPLAY_NAME].strip()
            if cleaned:
                return cleaned
    return ""


def _session_roles(claims: Mapping[str, Any]) -> frozenset[str]:
    """Realm roles of the session token: the flat `roles` claim, else `realm_access.roles`.

    The flat claim comes with the scope `papaia-person`. A client with Keycloak's
    default scopes gets the same roles of its token scope in `realm_access` only.
    The flat claim wins when both are there. Bearer tokens never take this path:
    the check chain reads the flat claim alone.
    """
    if "roles" in claims:
        return _roles(claims["roles"])
    realm = claims.get("realm_access")
    if realm is None:
        return frozenset()
    if not isinstance(realm, dict):
        raise SignInError(ErrorClass.UNAUTHENTICATED, "access_token_roles")
    return _roles(realm.get("roles", []))


def _roles(value: object) -> frozenset[str]:
    """A list of realm roles as a set; a malformed list creates no session."""
    if (
        not isinstance(value, list)
        or len(value) > MAX_ROLES
        or not all(isinstance(role, str) and _ROLE.fullmatch(role) for role in value)
    ):
        raise SignInError(ErrorClass.UNAUTHENTICATED, "access_token_roles")
    return frozenset(value)
