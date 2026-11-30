"""Routes of the proof report in the archive (DAT-13, PLT-72; d&a 1.13, 1.20).

- `GET /api/v1/analyses/{id}/archive?version=n`: the archive targets offered
  for that analysis version: catalog entries that declare `upload_document` as
  a write at most once and admit the version's data class (DAT-13-A6). The
  interface offers "Im Archiv ablegen" only with at least one target.
- `POST /api/v1/analyses/{id}/archive` with
  `{"version": n, "target": "<catalog id>", "title": "...", "confirmed": true}`:
  the request the confirmation dialog sends once the person confirmed target
  and title. Without `"confirmed": true` nothing is read and nothing written
  (DAT-13-A3). The analysis is executed afresh with the person's exchanged
  token, rendered as a PDF in memory and uploaded with her token, once
  (`at_most_once`); `201` with the receipt.

Only the person who made the analysis archives it or sees its targets; anyone
else gets the same 404 as for an analysis that does not exist. Only a session
of Data's own interface writes: a received token is never used for the
archive (403). Refusals: data class above the target 403 `PK-CLASS-001`
(nothing is read), no right to add documents in the archive 403
`PK-ACCESS-001` (DAT-13-A5), no answer in time 504 `PK-UPSTREAM-001` ("Ablage
unklar", never repeated). Every attempt leaves one `papaia.audit/1` row
(`archive_analysis`, object `analysis` `id@version`, data class), and the
upload its caller row with the target under the same correlation id
(DAT-13-A4); never the title, the report or a token.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, Request
from fastapi.responses import Response
from papaia_kit import data_classes
from papaia_kit.errors import ErrorClass
from starlette.concurrency import run_in_threadpool

from papaia_data.archive.execution import NotExecutable, ReferenceExecution
from papaia_data.archive.report import Report, iso
from papaia_data.authz import Caller
from papaia_data.definitions import model
from papaia_data.definitions.api import _json_body, _refusal, _Refused, _reply
from papaia_data.definitions.model import InvalidDefinition, Ref, Version
from papaia_data.identity import UI_CLIENT
from papaia_data.sources import Source, SourceError, ToolResult
from papaia_data.sources.catalog import ENTRY_ID
from papaia_data.sources.gateway import WRITE_UNCLEAR
from papaia_data.sources.results import structured

if TYPE_CHECKING:
    from papaia_data.app import Services

__all__ = ["OPERATION", "UPLOAD", "register"]

log = logging.getLogger("papaia_data.archive")

OPERATION: Final = "archive_analysis"
READ_TARGETS: Final = "read_archive_targets"
UPLOAD: Final = "upload_document"
MAX_TITLE: Final = 128
_FIELDS: Final = frozenset({"version", "target", "title", "confirmed"})
_INPUT: Final = "PK-INPUT-001"
_ACCESS: Final = "PK-ACCESS-001"
_CLASS: Final = "PK-CLASS-001"
_UPSTREAM: Final = "PK-UPSTREAM-001"
_INTERNAL: Final = "PK-INTERNAL-001"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_TASK = re.compile(r"[A-Za-z0-9-]{1,64}")
_DENIED: Final = frozenset({_ACCESS, _CLASS})


class _Stop(Exception):  # noqa: N818 - carries the answer of a refused request
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.refused = _Refused(code, status)
        self.code = code
        # A refusal of a right is `denied` in the audit row; any other `error`.
        forbidden = status == 403  # noqa: PLR2004 - HTTP status
        self.result = "denied" if forbidden and code in _DENIED else "error"


def _title(raw: object) -> str:
    if (
        not isinstance(raw, str)
        or not raw
        or raw != raw.strip()
        or len(raw) > MAX_TITLE
        or _CONTROL.search(raw)
    ):
        raise _Stop(_INPUT, 422)
    return raw


def _order(body: dict[str, Any]) -> tuple[int, str, str]:
    """Version, target and title of a confirmed request; 422 for anything else."""
    if set(body) != _FIELDS or body["confirmed"] is not True:
        raise _Stop(_INPUT, 422)
    target = body["target"]
    if not isinstance(target, str) or not ENTRY_ID.fullmatch(target):
        raise _Stop(_INPUT, 422)
    try:
        version = model.version_number(body["version"])
    except InvalidDefinition:
        raise _Stop(_INPUT, 422) from None
    return version, target, _title(body["title"])


def _version_query(query: str) -> int:
    pairs = parse_qsl(query, keep_blank_values=True)
    if len(pairs) != 1 or pairs[0][0] != "version":
        raise _Stop(_INPUT, 422)
    raw = pairs[0][1]
    if not raw.isascii() or not raw.isdigit() or len(raw) > 10:  # noqa: PLR2004 - digits of int32
        raise _Stop(_INPUT, 422)
    try:
        return model.version_number(int(raw))
    except InvalidDefinition:
        raise _Stop(_INPUT, 422) from None


def _limit(target: Source) -> str | None:
    """The highest data class the target's upload admits; None without an upload."""
    declared = target.operation(UPLOAD)
    return None if declared is None else str(declared["data_class_max"])


def _admits(target: Source, data_class: str) -> bool:
    limit = _limit(target)
    return limit is not None and not data_classes.exceeds(data_class, limit)


def _task(result: ToolResult, cid: str) -> str | None:
    """The archive's task id of the upload, when it names one in a known form."""
    try:
        answer: Mapping[str, Any] = structured(result, cid)
    except SourceError:
        return None
    for key in ("task_id", "result"):
        value = answer.get(key)
        if isinstance(value, str) and _TASK.fullmatch(value):
            return value
    return None


def _source_stop(refused: SourceError) -> _Stop:
    if refused.reason == WRITE_UNCLEAR:
        # "Ablage unklar": the archive may hold the report; never repeated.
        return _Stop(_UPSTREAM, 504)
    if refused.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND:
        return _Stop(_ACCESS, 403)
    return _Stop(refused.code, refused.status)


class Desk:
    """The rules of the proof report, independent of the routes."""

    def __init__(self, services: Services) -> None:
        self.services = services
        self.store = services.store
        self.gateway = services.sources
        self.execution = ReferenceExecution(services.sources)

    async def owned(self, analysis_id: str, version: int, caller: Caller) -> Version:
        found = await self.store.version("analysis", analysis_id, version)
        if found is None or found.responsible_sub != caller.sub:
            raise _Stop(_ACCESS, 404)
        return found

    def targets(self, data_class: str) -> list[Source]:
        return [t for t in self.gateway.catalog.writers(UPLOAD) if _admits(t, data_class)]

    async def listing(self, request: Request, caller: Caller) -> dict[str, Any]:
        analysis_id = _path_id(request.path_params["analysis_id"])
        version = _version_query(request.url.query)
        analysis = await self.owned(analysis_id, version, caller)
        targets = self.targets(analysis.data_class)
        return {
            "analysis": {"id": analysis.id, "version": analysis.version},
            "data_class": analysis.data_class,
            "offered": bool(targets),
            "targets": [
                {
                    "id": t.id,
                    "title": dict(t.entry.data["title"]),
                    "data_class_max": _limit(t),
                }
                for t in targets
            ],
        }

    async def metrics(self, analysis: Version) -> list[tuple[Version, Version]]:
        pairs = []
        for ref in model.metric_refs(analysis.content):
            metric = await self.store.version("metric", ref.id, ref.version)
            dataset = None
            if metric is not None:
                used = Ref(**metric.content["dataset"])
                dataset = await self.store.version("dataset", used.id, used.version)
            if metric is None or dataset is None:
                raise _Stop(_INTERNAL, 500)
            pairs.append((metric, dataset))
        return pairs

    async def store_report(
        self, request: Request, caller: Caller, analysis_id: str, seen: dict[str, Any]
    ) -> dict[str, Any]:
        # The rights check let the caller through; only the own session of
        # Data's interface writes to the archive, never a received token.
        if caller.azp != UI_CLIENT or caller.session is None:
            raise _Stop(_ACCESS, 403)
        try:
            body = await _json_body(request)
        except _Refused:
            raise _Stop(_INPUT, 422) from None
        version, target_id, title = _order(body)
        analysis = await self.owned(analysis_id, version, caller)
        seen.update(version=version, data_class=analysis.data_class)
        target = next((t for t in self.gateway.catalog.writers(UPLOAD) if t.id == target_id), None)
        if target is None:
            raise _Stop(_INPUT, 422)
        if not _admits(target, analysis.data_class):
            raise _Stop(_CLASS, 403)
        metrics = await self.metrics(analysis)
        try:
            self.execution.plan(analysis, metrics)
        except NotExecutable:
            raise _Stop(_INPUT, 422) from None
        return await run_in_threadpool(
            self._produce, caller, analysis, metrics, (target.id, title), seen
        )

    def _produce(
        self,
        caller: Caller,
        analysis: Version,
        metrics: list[tuple[Version, Version]],
        order: tuple[str, str],
        seen: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute afresh, render in memory, upload once (blocking: runs in a worker)."""
        target_id, title = order
        try:
            results = self.execution.run(caller, analysis, metrics)
        except SourceError as refused:
            raise _source_stop(refused) from None
        report = Report(
            title=title,
            analysis=analysis,
            results=results,
            target=target_id,
            sub=caller.sub,
            display_name=caller.display_name,
            made_at=self.gateway.now(),
        )
        document = report.pdf()
        arguments = {
            "file_base64": base64.b64encode(document).decode("ascii"),
            "filename": f"nachweis-{analysis.id}-v{analysis.version}.pdf",
            "title": title,
        }
        try:
            reading = self.gateway.write(caller, target_id, UPLOAD, arguments)
        except SourceError as refused:
            raise _source_stop(refused) from None
        seen["bytes"] = len(document)
        return {
            "state": "stored",
            "analysis": {"id": analysis.id, "version": analysis.version},
            "target": target_id,
            "title": title,
            "task_id": _task(reading.result, caller.correlation_id),
            "report": {"sha256": hashlib.sha256(document).hexdigest(), "bytes": len(document)},
            "stored_at": iso(report.made_at),
            "correlation_id": caller.correlation_id,
        }


def _path_id(raw: str) -> str:
    try:
        return model.object_id(raw)
    except InvalidDefinition:
        raise _Stop(_INPUT, 422) from None


def register(routes: FastAPI, services: Services) -> None:
    """Add the two routes of the proof report to the application."""
    desk = Desk(services)
    write_guard = services.access.guard(OPERATION)
    read_guard = services.access.guard(READ_TARGETS)
    path = "/api/v1/analyses/{analysis_id}/archive"

    @routes.get(path)
    async def targets(request: Request, caller: Caller = Depends(read_guard)) -> Response:  # noqa: B008
        try:
            listing = await desk.listing(request, caller)
        except _Stop as stop:
            return _refusal(caller, stop.refused)
        return _reply(caller, listing)

    @routes.post(path)
    async def store(request: Request, caller: Caller = Depends(write_guard)) -> Response:  # noqa: B008
        try:
            analysis_id: str | None = model.object_id(request.path_params["analysis_id"])
        except InvalidDefinition:
            analysis_id = None
        seen: dict[str, Any] = {}

        async def audit(result: str, code: str | None) -> None:
            version = seen.get("version")
            object_ref = None
            if analysis_id is not None:
                shown = analysis_id if version is None else f"{analysis_id}@{version}"
                object_ref = {"type": "analysis", "id": shown}
            await services.access.record(
                caller,
                OPERATION,
                result=result,
                object_ref=object_ref,
                data_class=seen.get("data_class"),
                error_code=code,
                detail={"bytes": seen["bytes"]} if "bytes" in seen else None,
            )

        try:
            if analysis_id is None:
                raise _Stop(_INPUT, 422)
            receipt = await desk.store_report(request, caller, analysis_id, seen)
        except _Stop as stop:
            await audit(stop.result, stop.code)
            return _refusal(caller, stop.refused)
        except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
            # The type only: a message can quote stored values or an address.
            log.error("proof report failed: %s", type(failed).__name__)
            await audit("error", _INTERNAL)
            return _refusal(caller, _Refused(_INTERNAL, 500))
        await audit("allowed", None)
        return _reply(caller, receipt, 201)
