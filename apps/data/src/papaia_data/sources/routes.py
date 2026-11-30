"""Routes of the sources (DAT-09-A1, PLT-47-A1; protection d&a 1.7, DAT-22).

- `GET  /api/v1/sources`: the sources the platform catalog offers. The list is
  an offer, not a permission: every call is decided by the source with the
  person's rights. Catalog ids, titles and reading tools only; no address.
- `GET  /api/v1/sources/{id}/protection`: limits and lock of a source
- `PUT  /api/v1/sources/{id}/limits`: new limits (`max_rows`, `timeout_s`,
  `concurrent`), each at most the annex value
- `POST /api/v1/sources/{id}/lock`: lock the source (`reason`, required)
- `POST /api/v1/sources/{id}/unlock`: lift the lock (empty object)
- `GET  /api/v1/evidence/{id}`: how a number was computed (DAT-04-A1), for the
  person who read it; for anyone else it does not exist (`forbidden_or_not_found`)
- `POST /api/v1/evidence/{id}/sample`: at most 20 rows, read now with the
  caller's token and never stored (DAT-04-A3). The selection travels in the
  body, never in the address, so its values reach no access log; it must match
  the evidence. Every answer carries `Cache-Control: no-store` (d&a 1.9).

The protection routes are for `data-admin` only. A change is stored first and
applied right after, without a restart; locking aborts the running calls of
the source. Every change, also a refused or failed one, hands one
`papaia.audit/1` row to the audit sink, naming the source by catalog id; the
reason of a lock is free text and never part of the row. The id only has to
be well formed: a source can be locked before the catalog offers it again.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.errors import CONTENT_TYPE, ErrorClass, build_envelope

from papaia_data.authz import Access, Caller
from papaia_data.sources.catalog import ENTRY_ID, SourceCatalog
from papaia_data.sources.errors import SourceError
from papaia_data.sources.evidence import EVIDENCE_ID, Readings
from papaia_data.sources.evidence import FORMAT as EVIDENCE_FORMAT
from papaia_data.sources.gateway import SourceGateway
from papaia_data.sources.limit_store import LimitStore
from papaia_data.sources.protection import (
    InvalidSetting,
    Limits,
    SourceLock,
    SourceSetting,
    lock_reason,
)

__all__ = ["FORMAT", "PROTECTION_FORMAT", "SAMPLE_FORMAT", "register"]

log = logging.getLogger("papaia_data.sources")

FORMAT = "papaia-data.sources/1"
PROTECTION_FORMAT = "papaia-data.source-protection/1"
SAMPLE_FORMAT: Final = "papaia-data.evidence-sample/1"
MAX_BODY: Final = 4 * 1024
# A sample request carries the selection of the reading again.
MAX_SAMPLE_BODY: Final = 16 * 1024
_NO_STORE = {"Cache-Control": "no-store"}
_INPUT: Final = "PK-INPUT-001"
_INTERNAL: Final = "PK-INTERNAL-001"

type Change = Callable[[SourceSetting, dict[str, Any], Caller, datetime], SourceSetting]


class _Invalid(Exception):  # noqa: N818 - answered as 422
    pass


def register(
    routes: FastAPI,
    catalog: SourceCatalog,
    access: Access,
    readings: Readings,
    *,
    gateway: SourceGateway,
    store: LimitStore,
) -> None:
    list_sources = access.guard("list_sources")

    @routes.get("/api/v1/sources")
    # A default, not `Annotated`: the guard is local to this function.
    def sources(caller: Caller = Depends(list_sources)) -> JSONResponse:  # noqa: B008
        return JSONResponse(
            {"format": FORMAT, "sources": catalog.sources()},
            headers={**_NO_STORE, CORRELATION_HEADER: caller.correlation_id},
        )

    _register_protection(routes, access, gateway, store)
    _register_evidence(routes, access, readings)


def _no_store(caller: Caller, body: dict[str, Any]) -> JSONResponse:
    return JSONResponse(body, headers={**_NO_STORE, CORRELATION_HEADER: caller.correlation_id})


def _source_refusal(refused: SourceError) -> JSONResponse:
    envelope = build_envelope(
        refused.code, correlation_id=refused.correlation_id, status=refused.status
    )
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def _evidence_id(request: Request, caller: Caller) -> str:
    raw = request.path_params["evidence_id"]
    if request.url.query or not EVIDENCE_ID.fullmatch(raw):
        raise SourceError(ErrorClass.INVALID_INPUT, "evidence_id", caller.correlation_id)
    return str(raw)


async def _selection(request: Request, caller: Caller) -> object:
    """The selection of the body `{"selection": ...}`; nothing else is accepted."""
    invalid = SourceError(ErrorClass.INVALID_INPUT, "body", caller.correlation_id)
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    declared = request.headers.get("content-length")
    if media != "application/json" or (
        declared is not None and (not declared.isdigit() or int(declared) > MAX_SAMPLE_BODY)
    ):
        raise invalid
    received = bytearray()
    async for chunk in request.stream():
        received += chunk
        if len(received) > MAX_SAMPLE_BODY:
            raise invalid
    try:
        body = json.loads(bytes(received), parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        raise invalid from None
    if not isinstance(body, dict) or set(body) != {"selection"}:
        raise invalid
    return body["selection"]


def _register_evidence(routes: FastAPI, access: Access, readings: Readings) -> None:
    read_evidence = access.guard("read_evidence")
    read_sample = access.guard("read_evidence_sample")

    @routes.get("/api/v1/evidence/{evidence_id}")
    async def evidence(
        request: Request,
        caller: Caller = Depends(read_evidence),  # noqa: B008
    ) -> JSONResponse:
        try:
            found = await readings.evidence(caller, _evidence_id(request, caller))
        except SourceError as refused:
            return _source_refusal(refused)
        return _no_store(caller, {"format": EVIDENCE_FORMAT, "evidence": found.to_dict()})

    @routes.post("/api/v1/evidence/{evidence_id}/sample")
    async def sample(
        request: Request,
        caller: Caller = Depends(read_sample),  # noqa: B008
    ) -> JSONResponse:
        try:
            evidence_id = _evidence_id(request, caller)
            rows = await readings.sample(caller, evidence_id, await _selection(request, caller))
        except SourceError as refused:
            return _source_refusal(refused)
        body = {
            "format": SAMPLE_FORMAT,
            "evidence_id": evidence_id,
            "rows": [dict(r) for r in rows],
        }
        return _no_store(caller, body)


def _reply(caller: Caller, entry_id: str, setting: SourceSetting) -> JSONResponse:
    body = {"format": PROTECTION_FORMAT, "id": entry_id, **setting.to_dict()}
    return JSONResponse(body, headers={**_NO_STORE, CORRELATION_HEADER: caller.correlation_id})


def _refusal(caller: Caller, code: str, status: int) -> JSONResponse:
    envelope = build_envelope(code, correlation_id=caller.correlation_id, status=status)
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def _entry_id(value: str) -> str:
    if not ENTRY_ID.fullmatch(value):
        raise _Invalid
    return value


def _reject_constant(name: str) -> object:
    raise ValueError(f"constant {name} is not JSON")


async def _json_object(request: Request) -> dict[str, Any]:
    """A JSON object of at most `MAX_BODY` bytes, without a query."""
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media != "application/json" or request.url.query:
        raise _Invalid
    received = bytearray()
    async for chunk in request.stream():
        received += chunk
        if len(received) > MAX_BODY:
            raise _Invalid
    try:
        body = json.loads(bytes(received), parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        raise _Invalid from None
    if not isinstance(body, dict):
        raise _Invalid
    return body


def _set_limits(
    old: SourceSetting, body: dict[str, Any], caller: Caller, now: datetime
) -> SourceSetting:
    return SourceSetting(Limits.from_body(body), old.lock, caller.sub, now)


def _lock(old: SourceSetting, body: dict[str, Any], caller: Caller, now: datetime) -> SourceSetting:
    if set(body) != {"reason"}:
        raise InvalidSetting("lock: exactly reason")
    lock = SourceLock(since=now, reason=lock_reason(body["reason"]), by=caller.sub)
    return SourceSetting(old.limits, lock, caller.sub, now)


def _unlock(
    old: SourceSetting, body: dict[str, Any], caller: Caller, now: datetime
) -> SourceSetting:
    if body:
        raise InvalidSetting("unlock: an empty object")
    return SourceSetting(old.limits, None, caller.sub, now)


_CHANGES: Final[tuple[tuple[str, str, str, Change], ...]] = (
    ("PUT", "/api/v1/sources/{source_id}/limits", "set_source_limits", _set_limits),
    ("POST", "/api/v1/sources/{source_id}/lock", "lock_source", _lock),
    ("POST", "/api/v1/sources/{source_id}/unlock", "unlock_source", _unlock),
)


def _register_protection(
    routes: FastAPI, access: Access, gateway: SourceGateway, store: LimitStore
) -> None:
    read_guard = access.guard("read_source_protection")
    protection = gateway.protection

    @routes.get("/api/v1/sources/{source_id}/protection")
    def read(source_id: str, request: Request, caller: Caller = Depends(read_guard)) -> Response:  # noqa: B008
        if request.url.query or not ENTRY_ID.fullmatch(source_id):
            return _refusal(caller, _INPUT, 422)
        return _reply(caller, source_id, protection.setting(source_id))

    # One change at a time: each starts from the setting the one before left.
    changing = asyncio.Lock()
    for method, path, operation, change in _CHANGES:
        _register_change(
            routes, access, (method, path, operation), change, (gateway, store, changing)
        )


def _register_change(
    routes: FastAPI,
    access: Access,
    route: tuple[str, str, str],
    change: Change,
    parts: tuple[SourceGateway, LimitStore, asyncio.Lock],
) -> None:
    method, path, operation = route
    gateway, store, changing = parts
    guard = access.guard(operation)
    protection = gateway.protection

    async def handle(source_id: str, request: Request, caller: Caller = Depends(guard)) -> Response:  # noqa: B008
        async def audit(result: str, code: str | None = None) -> None:
            shown = source_id if ENTRY_ID.fullmatch(source_id) else None
            await access.record(
                caller,
                operation,
                result=result,
                object_ref=None if shown is None else {"type": "source", "id": shown},
                error_code=code,
            )

        try:
            entry_id = _entry_id(source_id)
            body = await _json_object(request)
        except _Invalid:
            await audit("error", _INPUT)
            return _refusal(caller, _INPUT, 422)
        async with changing:
            try:
                now = datetime.fromtimestamp(access.now(), UTC)
                new = change(protection.setting(entry_id), body, caller, now)
            except InvalidSetting:
                await audit("error", _INPUT)
                return _refusal(caller, _INPUT, 422)
            try:
                await store.save(entry_id, new)
            except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
                # The type only: a driver message can quote stored values.
                log.error("source protection %s failed: %s", operation, type(failed).__name__)
                await audit("error", _INTERNAL)
                return _refusal(caller, _INTERNAL, 500)
            aborted = protection.apply(entry_id, new)
        await audit("allowed")
        log.info(
            "source protection changed: correlation_id=%s catalog_id=%s operation=%s aborted=%d",
            caller.correlation_id,
            entry_id,
            operation,
            aborted,
        )
        return _reply(caller, entry_id, new)

    routes.add_api_route(path, handle, methods=[method])
