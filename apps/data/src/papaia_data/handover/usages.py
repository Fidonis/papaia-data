"""Studio reports the usages of metric versions in its apps (DAT-20, RE-52; modul-studio S-16).

- `POST /api/v1/usages`, body `{event, app: {id, title, url}, metric: {id,
  version}}`: the app is bound to the metric version. `event` is one of
  `created`, `version_changed`, `review_requested`, `review_decided`,
  `shared`; the review and sharing events set the state of the project
  (`vorhaben.zustand`, UXA-P04), a version change moves the usage to the new
  version and keeps the state (DAT-20-A2).
- `DELETE /api/v1/usages?app_id=<id>[&metric_id=<id>]`: the app was deleted in
  Studio (or no longer uses the metric); its usages go (DAT-20-A3). `204`
  whether or not something was there, so a repeated deletion is harmless.

Only Studio's gateway reports, with the token of the app's owner (pairing
`papaia-studio-gateway` -> `papaia-data`); a session of Data's own interface or
another client gets 403. An app belongs to the person who reported it first:
anyone else gets the same 404 as for a version that does not exist, and
deletes nothing. A withdrawn version takes no usage (409
`DATA-VERSION-WITHDRAWN`). Every report, also a refused one, leaves one
`papaia.audit/1` row with the correlation id, naming the metric version or
the app by id only; never a title, an address or a token.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.responses import Response
from papaia_kit.authz import CORRELATION_HEADER

from papaia_data.authz import Caller
from papaia_data.definitions import model
from papaia_data.definitions.api import _json_body, _refusal, _Refused, _reply
from papaia_data.definitions.model import InvalidDefinition
from papaia_data.definitions.store import DashboardUsage, UnknownObject, Withdrawn
from papaia_data.handover.fetch import WITHDRAWN_CODE

if TYPE_CHECKING:
    from papaia_data.app import Services

__all__ = ["EVENTS", "STUDIO_GATEWAY", "register"]

log = logging.getLogger("papaia_data.handover")

# The client of Studio's gateway: the only one that reports usages.
STUDIO_GATEWAY: Final = "papaia-studio-gateway"
RECORD: Final = "record_metric_usage"
DELETE: Final = "delete_metric_usage"
# Event -> state of the project; None keeps the stored state.
EVENTS: Final[dict[str, str | None]] = {
    "created": "entwurf_in_studio",
    "version_changed": None,
    "review_requested": "wartet_auf_pruefung",
    "review_decided": "entwurf_in_studio",
    "shared": "geteilt",
}
_INPUT: Final = "PK-INPUT-001"
_ACCESS: Final = "PK-ACCESS-001"
_INTERNAL: Final = "PK-INTERNAL-001"
_APP_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}")
_URL: Final = re.compile(r"https://[\x21-\x7e]{1,2040}")
_HIDDEN: Final = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_MAX_TITLE: Final = 120


def _invalid() -> _Refused:
    return _Refused(_INPUT, 422)


def _app_id(value: object) -> str:
    if not isinstance(value, str) or not _APP_ID.fullmatch(value):
        raise _invalid()
    return value


def _title(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_TITLE:
        raise _invalid()
    if _HIDDEN.search(value):
        raise _invalid()
    return value


def _url(value: object) -> str:
    if not isinstance(value, str) or not _URL.fullmatch(value):
        raise _invalid()
    parts = urlsplit(value)
    if not parts.hostname or parts.username is not None or parts.password is not None:
        raise _invalid()
    return value


def _object(value: object, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise _invalid()
    return value


def usage_of(body: dict[str, Any], owner: str) -> DashboardUsage:
    """The checked report: exactly the known fields, each by type, form and length."""
    _object(body, {"event", "app", "metric"})
    event = body["event"]
    if not isinstance(event, str) or event not in EVENTS:
        raise _invalid()
    app = _object(body["app"], {"id", "title", "url"})
    metric = _object(body["metric"], {"id", "version"})
    try:
        metric_id = model.object_id(metric["id"])
        version = model.version_number(metric["version"])
    except InvalidDefinition:
        raise _invalid() from None
    return DashboardUsage(
        app_id=_app_id(app["id"]),
        metric_id=metric_id,
        metric_version=version,
        owner_sub=owner,
        title=_title(app["title"]),
        url=_url(app["url"]),
        state=EVENTS[event],
    )


def _from_studio(caller: Caller) -> None:
    if caller.session is not None or caller.azp != STUDIO_GATEWAY:
        raise _Refused(_ACCESS, 403)


def _deletion(request: Request) -> tuple[str, str | None]:
    pairs = request.query_params.multi_items()
    names = [name for name, _ in pairs]
    if len(names) != len(set(names)) or not set(names) <= {"app_id", "metric_id"}:
        raise _invalid()
    given = dict(pairs)
    if "app_id" not in given:
        raise _invalid()
    metric_id = given.get("metric_id")
    if metric_id is not None:
        try:
            metric_id = model.object_id(metric_id)
        except InvalidDefinition:
            raise _invalid() from None
    return _app_id(given["app_id"]), metric_id


def register(routes: FastAPI, services: Services) -> None:
    """Add the two routes of the usages to the application."""
    store = services.store
    record_guard = services.access.guard(RECORD)
    delete_guard = services.access.guard(DELETE)

    @routes.post("/api/v1/usages")
    async def record(request: Request, caller: Caller = Depends(record_guard)) -> Response:  # noqa: B008
        seen: dict[str, Any] = {}

        async def action() -> Response:
            _from_studio(caller)
            usage = usage_of(await _json_body(request), caller.sub)
            seen["object_ref"] = {
                "type": "metric",
                "id": f"{usage.metric_id}@{usage.metric_version}",
            }
            version = await store.version("metric", usage.metric_id, usage.metric_version)
            if version is not None:
                seen["data_class"] = version.data_class
            try:
                stored = await store.record_usage(usage)
            except UnknownObject:
                raise _Refused(_ACCESS, 404) from None
            except Withdrawn:
                raise _Refused(WITHDRAWN_CODE, 409) from None
            return _reply(caller, stored.to_dict())

        return await _audited(services, caller, RECORD, seen, action)

    @routes.delete("/api/v1/usages")
    async def delete(request: Request, caller: Caller = Depends(delete_guard)) -> Response:  # noqa: B008
        seen: dict[str, Any] = {}

        async def action() -> Response:
            _from_studio(caller)
            app_id, metric_id = _deletion(request)
            seen["object_ref"] = {"type": "app", "id": app_id}
            count = await store.drop_usages(app_id, owner=caller.sub, metric_id=metric_id)
            seen["detail"] = {"count": count}
            headers = {"Cache-Control": "no-store", CORRELATION_HEADER: caller.correlation_id}
            return Response(status_code=204, headers=headers)

        return await _audited(services, caller, DELETE, seen, action)


async def _audited(
    services: Services,
    caller: Caller,
    operation: str,
    seen: dict[str, Any],
    action: Callable[[], Awaitable[Response]],
) -> Response:
    """Run a report and hand one audit row to the sink, whatever the outcome."""

    async def audit(result: str, code: str | None) -> None:
        await services.access.record(
            caller,
            operation,
            result=result,
            object_ref=seen.get("object_ref"),
            data_class=seen.get("data_class"),
            error_code=code,
            detail=seen.get("detail") if code is None else None,
        )

    try:
        answer = await action()
    except _Refused as refused:
        await audit("denied" if refused.status == 403 else "error", refused.code)  # noqa: PLR2004
        return _refusal(caller, refused)
    except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
        log.error("usage report failed: %s", type(failed).__name__)
        await audit("error", _INTERNAL)
        return _refusal(caller, _Refused(_INTERNAL, 500))
    await audit("allowed", None)
    return answer
