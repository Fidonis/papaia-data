"""HTTP routes of the sign-in of Data's own interface.

- `GET /auth/login?next=<path>`: starts the code flow of `papaia-data-ui`.
- `GET /auth/callback`: the issuer's answer; creates the session.
- `POST /auth/logout`: ends the session and the single sign-on session.
- `GET /api/v1/session`: whether the caller is signed in with a Data role
  (rule `read_session` of `papaia_data.authz`; 401 or 403 otherwise).

Cookies: `__Host-` prefix, `HttpOnly`, `Secure`, `SameSite=Lax`, path `/`;
they hold random keys only, never a token (PLT-29-A2). No token, code or state
reaches a log, a response body or a URL that Data builds after the callback.
"""

from __future__ import annotations

import logging
from typing import Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from papaia_kit.correlation import accept_correlation_id
from papaia_kit.errors import CONTENT_TYPE, ErrorClass, build_envelope

from papaia_data.authz import Access, Caller
from papaia_data.identity import SESSION_COOKIE
from papaia_data.identity.exchange import SelfExchange
from papaia_data.identity.signin import Session, SignIn, SignInError

log = logging.getLogger("papaia_data.identity")

__all__ = ["BINDING_COOKIE", "SESSION_COOKIE", "current_session", "register"]

BINDING_COOKIE: Final = "__Host-data-signin"
CORRELATION_HEADER: Final = "X-Papaia-Correlation-Id"
_NO_STORE: Final = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_CODES: Final = {
    ErrorClass.UNAUTHENTICATED: "PK-AUTH-001",
    ErrorClass.INVALID_INPUT: "PK-INPUT-001",
    ErrorClass.UPSTREAM_UNAVAILABLE: "PK-UPSTREAM-001",
    ErrorClass.CONTRACT_MISMATCH: "PK-CONTRACT-001",
}
_MAX_QUERY: Final = 4096


def _error(error_class: ErrorClass, correlation_id: str) -> JSONResponse:
    envelope = build_envelope(
        _CODES.get(error_class, "PK-INTERNAL-001"), correlation_id=correlation_id
    )
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        name, value, max_age=max_age, path="/", secure=True, httponly=True, samesite="lax"
    )


def _clear_cookie(response: Response, name: str) -> None:
    response.delete_cookie(name, path="/", secure=True, httponly=True, samesite="lax")


def _single_values(request: Request) -> dict[str, str] | None:
    """The query as a mapping, or None when a parameter repeats or it is too long."""
    if len(request.url.query) > _MAX_QUERY:
        return None
    items = request.query_params.multi_items()
    values = dict(items)
    return values if len(values) == len(items) else None


def current_session(request: Request, sign_in: SignIn) -> Session | None:
    """The session of the request's cookie; None when it is missing or over."""
    return sign_in.sessions.get(request.cookies.get(SESSION_COOKIE))


def register(routes: FastAPI, sign_in: SignIn, exchange: SelfExchange, access: Access) -> None:
    """Add the routes to the application itself, so `check_routes` sees each one."""
    read_session = access.guard("read_session")

    @routes.get("/auth/login")
    def login(request: Request) -> Response:
        cid = accept_correlation_id(request.headers.get(CORRELATION_HEADER))
        query = _single_values(request)
        if query is None or not set(query) <= {"next"}:
            return _error(ErrorClass.INVALID_INPUT, cid)
        try:
            location, binding = sign_in.start(query.get("next"))
        except SignInError as exc:
            log.warning("sign-in not started: reason=%s correlation_id=%s", exc.reason, cid)
            return _error(exc.error_class, cid)
        response = RedirectResponse(location, status_code=302, headers=_NO_STORE)
        _set_cookie(response, BINDING_COOKIE, binding, 600)
        return response

    @routes.get("/auth/callback")
    def callback(request: Request) -> Response:
        cid = accept_correlation_id(request.headers.get(CORRELATION_HEADER))
        query = _single_values(request)
        if query is None:
            return _error(ErrorClass.INVALID_INPUT, cid)
        try:
            key, next_path = sign_in.finish(
                query, request.cookies.get(BINDING_COOKIE), correlation_id=cid
            )
        except SignInError as exc:
            log.warning("sign-in refused: reason=%s correlation_id=%s", exc.reason, cid)
            response: Response = _error(exc.error_class, cid)
            _clear_cookie(response, BINDING_COOKIE)
            return response
        session = sign_in.sessions.get(key)
        max_age = 0 if session is None else max(0, int(session.expires_at - sign_in.now()))
        # 303 to a local path: the code and the state leave the address bar.
        response = RedirectResponse(next_path, status_code=303, headers=_NO_STORE)
        _set_cookie(response, SESSION_COOKIE, key, max_age)
        _clear_cookie(response, BINDING_COOKIE)
        return response

    @routes.post("/auth/logout")
    def logout(request: Request) -> Response:
        cid = accept_correlation_id(request.headers.get(CORRELATION_HEADER))
        ended, location = sign_in.end(request.cookies.get(SESSION_COOKIE), correlation_id=cid)
        if ended is not None:
            # Exchanged tokens of the person go with the session.
            exchange.forget(ended.sub)
        response = RedirectResponse(location, status_code=303, headers=_NO_STORE)
        _clear_cookie(response, SESSION_COOKIE)
        return response

    @routes.get("/api/v1/session")
    # A default, not `Annotated`: the guard is local to this function, which a
    # postponed annotation could not resolve (`check_routes` would refuse it).
    def session(request: Request, caller: Caller = Depends(read_session)) -> Response:  # noqa: B008
        cid = caller.correlation_id
        if request.url.query:
            return _error(ErrorClass.INVALID_INPUT, cid)
        remaining = max(0, int(caller.expires_at - access.now()))
        return JSONResponse(
            {"signed_in": True, "expires_in": remaining},
            headers={**_NO_STORE, CORRELATION_HEADER: cid},
        )
