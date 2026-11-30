"""Routes of the export (DAT-24-A4, DAT-35, DAT-36; d&a 1.14 F-D14, 1.20).

- `GET /api/v1/analyses/{id}/export?version=n`: whether the CSV export is
  offered for that analysis version: only when its data class is not above
  the class the administration admits for export (`DATA_EXPORT_CLASS_MAX`).
  The interface shows "Exportieren" only when `offered` is true.
- `GET /api/v1/analyses/{id}/export/csv?version=n`: the ZIP of
  `papaia_data.export.bundle`, from a fresh execution with the person's
  exchanged token, made in memory and never stored. A class above the limit
  answers 403 `DATA-CLASS-EXPORT` before anything is read.
- `GET /api/v1/definitions/export`: every dataset and metric version in the
  exchange format `papaia.data-definitions/1`, checked against its field list.

Only the person who made the analysis sees its offer or exports it; anyone
else gets the same 404 as for an analysis that does not exist. Both exports
leave one `papaia.audit/1` row per attempt (`export_analysis`,
`export_definitions`) with object, data class and size, never a value.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import Response
from papaia_kit import data_classes
from papaia_kit.authz import CORRELATION_HEADER
from starlette.concurrency import run_in_threadpool

from papaia_data.archive.api import Desk, _path_id, _source_stop, _Stop, _version_query
from papaia_data.archive.execution import NotExecutable
from papaia_data.authz import Caller
from papaia_data.definitions.api import CLASS_EXPORT, _refusal, _Refused, _reply
from papaia_data.definitions.model import Kind, Version
from papaia_data.export import exchange
from papaia_data.export.bundle import Bundle
from papaia_data.sources import SourceError

if TYPE_CHECKING:
    from papaia_data.app import Services

__all__ = ["EXPORT", "EXPORT_DEFINITIONS", "READ_OFFER", "register"]

log = logging.getLogger("papaia_data.export")

EXPORT: Final = "export_analysis"
READ_OFFER: Final = "read_export_offer"
EXPORT_DEFINITIONS: Final = "export_definitions"
ZIP_TYPE: Final = "application/zip"
_INPUT: Final = "PK-INPUT-001"
_INTERNAL: Final = "PK-INTERNAL-001"
_EXCHANGED: Final[tuple[Kind, ...]] = ("dataset", "metric")


def exportable(data_class: str, limit: str) -> bool:
    """Whether a result of `data_class` may be exported under the limit `limit`."""
    return not data_classes.exceeds(data_class, limit)


class Export:
    """The rules of the CSV export, independent of the routes."""

    def __init__(self, services: Services) -> None:
        self.desk = Desk(services)
        self.limit = services.export_class_max

    async def owned(self, request: Request, caller: Caller) -> Version:
        analysis_id = _path_id(request.path_params["analysis_id"])
        return await self.desk.owned(analysis_id, _version_query(request.url.query), caller)

    async def offer(self, request: Request, caller: Caller) -> dict[str, Any]:
        analysis = await self.owned(request, caller)
        return {
            "analysis": {"id": analysis.id, "version": analysis.version},
            "data_class": analysis.data_class,
            "export_class_max": self.limit,
            "offered": exportable(analysis.data_class, self.limit),
        }

    async def bundle(self, request: Request, caller: Caller, seen: dict[str, Any]) -> Bundle:
        analysis = await self.owned(request, caller)
        seen.update(version=analysis.version, data_class=analysis.data_class)
        if not exportable(analysis.data_class, self.limit):
            # Before any reading: nothing of the result is computed (DAT-24-A4).
            raise _Stop(CLASS_EXPORT, 403)
        metrics = await self.desk.metrics(analysis)
        execution = self.desk.execution
        try:
            execution.plan(analysis, metrics)
        except NotExecutable:
            raise _Stop(_INPUT, 422) from None
        try:
            results = await run_in_threadpool(execution.run, caller, analysis, metrics)
        except SourceError as refused:
            raise _source_stop(refused) from None
        return Bundle(analysis, results, caller.sub, self.desk.gateway.now())


def _zip(caller: Caller, analysis: Version, content: bytes) -> Response:
    name = f"auswertung-{analysis.id}-v{analysis.version}.zip"
    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="{name}"',
        CORRELATION_HEADER: caller.correlation_id,
    }
    return Response(content, media_type=ZIP_TYPE, headers=headers)


def register(routes: FastAPI, services: Services) -> None:
    """Add the three export routes to the application."""
    _register_definitions(routes, services)
    export = Export(services)
    access = services.access
    offer_guard = access.guard(READ_OFFER)
    export_guard = access.guard(EXPORT)
    path = "/api/v1/analyses/{analysis_id}/export"

    @routes.get(path)
    async def offer(request: Request, caller: Caller = Depends(offer_guard)) -> Response:  # noqa: B008
        try:
            answer = await export.offer(request, caller)
        except _Stop as stop:
            return _refusal(caller, stop.refused)
        return _reply(caller, answer)

    @routes.get(f"{path}/csv")
    async def csv_export(request: Request, caller: Caller = Depends(export_guard)) -> Response:  # noqa: B008
        try:
            analysis_id: str | None = _path_id(request.path_params["analysis_id"])
        except _Stop:
            analysis_id = None
        seen: dict[str, Any] = {}

        async def audit(result: str, code: str | None) -> None:
            version = seen.get("version")
            object_ref = None
            if analysis_id is not None:
                shown = analysis_id if version is None else f"{analysis_id}@{version}"
                object_ref = {"type": "analysis", "id": shown}
            await access.record(
                caller,
                EXPORT,
                result=result,
                object_ref=object_ref,
                data_class=seen.get("data_class"),
                error_code=code,
                detail={"bytes": seen["bytes"]} if "bytes" in seen else None,
            )

        try:
            bundle = await export.bundle(request, caller, seen)
            content = bundle.zip()
        except _Stop as stop:
            refused = stop.code == CLASS_EXPORT or stop.result == "denied"
            await audit("denied" if refused else "error", stop.code)
            return _refusal(caller, stop.refused)
        except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
            # The type only: a message can quote values of a source.
            log.error("export failed: %s", type(failed).__name__)
            await audit("error", _INTERNAL)
            return _refusal(caller, _Refused(_INTERNAL, 500))
        seen["bytes"] = len(content)
        await audit("allowed", None)
        return _zip(caller, bundle.analysis, content)


async def _definitions_file(services: Services) -> dict[str, Any]:
    store = services.store
    versions: dict[Kind, list[Version]] = {}
    for kind in _EXCHANGED:
        heads = await store.latest(kind)
        versions[kind] = [v for head in heads for v in await store.history(kind, head.id)]
    return exchange.document(versions["dataset"], versions["metric"], services.sources.now())


def _register_definitions(routes: FastAPI, services: Services) -> None:
    access = services.access
    guard = access.guard(EXPORT_DEFINITIONS)

    @routes.get("/api/v1/definitions/export")
    async def definitions(request: Request, caller: Caller = Depends(guard)) -> Response:  # noqa: B008
        if request.url.query:
            await access.record(caller, EXPORT_DEFINITIONS, result="error", error_code=_INPUT)
            return _refusal(caller, _Refused(_INPUT, 422))
        try:
            built = await _definitions_file(services)
        except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
            # The path of a field outside the list, or the type: never a value.
            where = failed.where if isinstance(failed, exchange.FieldNotListed) else ""
            log.error("definitions export stopped: %s %s", type(failed).__name__, where)
            await access.record(caller, EXPORT_DEFINITIONS, result="error", error_code=_INTERNAL)
            return _refusal(caller, _Refused(_INTERNAL, 500))
        detail = {"count": len(built["datasets"]) + len(built["metrics"])}
        await access.record(caller, EXPORT_DEFINITIONS, detail=detail)
        return _reply(caller, built)
