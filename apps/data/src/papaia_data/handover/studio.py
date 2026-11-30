"""Studio's handover endpoint as Data finds and calls it (d&a 1.11; modul-studio S-15 no. 2).

The address comes from the platform catalog only: the entry with the audience
`papaia-studio` that admits persons, is not stopped and declares
`POST /api/v1/handover`. Without it the handover is not offered (DAT-18-A5).

Studio's answer is read strictly. `201`/`200` with a draft id and an https
draft address is a draft (a repeated handover answers 200 with the first
answer, STU-15-A5). Every other answer is a refusal named by its kind and, when
Studio sent a well-formed error code, by that code; Studio's texts are never
taken over (DAT-17-A4, DAT-18-A6):

- `contract`: Studio does not accept the object (422, unknown contract version)
- `right`: the person may not build in Studio (401, 403)
- `unavailable`: anything else, also no answer at all

Build right (d&a 1.10 step 5, oberflaeche 6.2; UXA-S04, RE-77): before the
handover Data compares the person's roles with `visible_for_roles` of
Studio's switcher surface (`ui[]` id `studio`). An empty list admits every
person; without the surface there is nothing to compare and Studio's own
check decides (its `403 STUDIO-BUILD-001` is the second safeguard). The
comparison only decides what Data offers; Studio checks the right itself.
"Baurecht anfragen" goes to `POST /api/v1/build-requests` of the same entry,
only when the entry declares it, with an empty object as body; `202` with
the state `requested` or `not_needed` is the only answer taken as done.
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol
from urllib.parse import urlsplit

from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.catalog import Catalog, State
from papaia_kit.errors import is_well_formed_code

__all__ = [
    "AUDIENCE",
    "BUILD_RIGHT_CODE",
    "Accepted",
    "JsonTransport",
    "Refused",
    "Requested",
    "Studio",
    "build_requests_url",
    "handover_url",
    "may_build",
]

AUDIENCE: Final = "papaia-studio"
PATH: Final = "/api/v1/handover"
BUILD_REQUESTS_PATH: Final = "/api/v1/build-requests"
# Studio's refusal of a person without build right (modul-studio S-15 no. 2).
BUILD_RIGHT_CODE: Final = "STUDIO-BUILD-001"
# Switcher id of Studio's surface in the platform catalog (platform-services 2.4).
SURFACE: Final = "studio"
_REQUEST_STATES: Final = frozenset({"requested", "not_needed"})
TIMEOUT: Final = 10.0
_MAX_URL = 2048
_DRAFT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}")
_URL_CHARACTERS = re.compile(r"[\x21-\x7e]+")


class JsonTransportProtocol(Protocol):
    def post_json(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]: ...


@dataclass(frozen=True)
class Accepted:
    """Studio made the private draft; the browser goes to `draft_url`."""

    draft_id: str
    draft_url: str


@dataclass(frozen=True)
class Refused:
    """Studio made no draft."""

    kind: Literal["contract", "right", "unavailable"]
    studio_code: str | None


@dataclass(frozen=True)
class Requested:
    """Studio took the build request (`requested`) or the person can build already."""

    state: Literal["requested", "not_needed"]


def handover_url(catalog: Catalog | None) -> str | None:
    """Address of Studio's handover endpoint, or None when the catalog offers none."""
    return _operation_url(catalog, PATH)


def build_requests_url(catalog: Catalog | None) -> str | None:
    """Address of Studio's build requests, or None when Studio does not declare them."""
    return _operation_url(catalog, BUILD_REQUESTS_PATH)


def may_build(catalog: Catalog | None, roles: frozenset[str]) -> bool:
    """Whether Data offers the handover to a person with `roles` (display only)."""
    surface = catalog.surface(SURFACE) if catalog is not None else None
    if surface is None or not surface.visible_for_roles:
        return True
    return not roles.isdisjoint(surface.visible_for_roles)


def _operation_url(catalog: Catalog | None, path: str) -> str | None:
    """Address of a POST operation of Studio's entry for persons."""
    if catalog is None:
        return None
    for entry_id in sorted(catalog.entries):
        entry = catalog.entries[entry_id]
        data = entry.data
        if (
            data.get("audience") != AUDIENCE
            or entry.state is State.STOPPED
            or "person" not in data.get("identity", ())
            or "address" not in data
        ):
            continue
        if any(
            op.get("via") == "rest" and op.get("method") == "POST" and op.get("path") == path
            for op in data.get("operations", ())
        ):
            return str(data["address"]).rstrip("/") + path
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class JsonTransport:
    """POST of a JSON body; no redirect, no proxy, at most `MAX_RESPONSE` bytes back."""

    MAX_RESPONSE = 64 * 1024

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def post_json(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        if urlsplit(url).scheme not in ("http", "https"):
            raise OSError("handover address must use http or https")
        request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")  # noqa: S310 - scheme checked above
        try:
            try:
                with self._opener.open(request, timeout=timeout) as response:
                    return int(response.status), self._read(response)
            except urllib.error.HTTPError as error:
                with error:
                    return int(error.code), self._read(error)
        except http.client.HTTPException as error:
            raise OSError(f"malformed response: {type(error).__name__}") from None

    def _read(self, response: Any) -> bytes:
        body = response.read(self.MAX_RESPONSE + 1)
        if not isinstance(body, bytes) or len(body) > self.MAX_RESPONSE:
            raise OSError(f"response larger than {self.MAX_RESPONSE} bytes")
        return body


class Studio:
    """Finds Studio in the catalog and sends it one handover object."""

    def __init__(
        self,
        catalog: Callable[[], Catalog | None],
        transport: JsonTransportProtocol | None = None,
        *,
        timeout: float = TIMEOUT,
    ) -> None:
        self._catalog = catalog
        self._transport = transport or JsonTransport()
        self._timeout = timeout

    def handover_url(self) -> str | None:
        return handover_url(self._catalog())

    def build_requests_url(self) -> str | None:
        return build_requests_url(self._catalog())

    def may_build(self, roles: frozenset[str]) -> bool:
        return may_build(self._catalog(), roles)

    def send(
        self, url: str, token: str, document: Mapping[str, Any], correlation_id: str
    ) -> Accepted | Refused:
        answer = self._post(url, token, document, correlation_id)
        return answer if isinstance(answer, Refused) else _outcome(*answer)

    def request_build(self, url: str, token: str, correlation_id: str) -> Requested | Refused:
        """Ask Studio for the build right of the token's person; the body names no one."""
        answer = self._post(url, token, {}, correlation_id)
        return answer if isinstance(answer, Refused) else _request_outcome(*answer)

    def _post(
        self, url: str, token: str, document: Mapping[str, Any], correlation_id: str
    ) -> tuple[int, bytes] | Refused:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            CORRELATION_HEADER: correlation_id,
        }
        body = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()
        try:
            return self._transport.post_json(url, body, headers, self._timeout)
        except OSError:
            return Refused("unavailable", None)


def _json(answer: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(answer)
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _draft_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > _MAX_URL or not _URL_CHARACTERS.fullmatch(value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
        return None
    return value


def _outcome(status: int, answer: bytes) -> Accepted | Refused:
    document = _json(answer)
    if status in (200, 201):
        if document is not None:
            draft_id, draft_url = document.get("draft_id"), _draft_url(document.get("draft_url"))
            if isinstance(draft_id, str) and _DRAFT_ID.fullmatch(draft_id) and draft_url:
                return Accepted(draft_id, draft_url)
        return Refused("unavailable", None)
    code = document.get("code") if document is not None else None
    named = code if is_well_formed_code(code) else None
    if status == 422:  # noqa: PLR2004 - HTTP status
        return Refused("contract", named)
    if status in (401, 403):
        return Refused("right", named)
    return Refused("unavailable", named)


def _request_outcome(status: int, answer: bytes) -> Requested | Refused:
    document = _json(answer)
    if status == 202:  # noqa: PLR2004 - HTTP status
        state = document.get("state") if document is not None else None
        if state in _REQUEST_STATES:
            return Requested(state)
        return Refused("unavailable", None)
    code = document.get("code") if document is not None else None
    named = code if is_well_formed_code(code) else None
    if status in (401, 403):
        return Refused("right", named)
    return Refused("unavailable", named)
