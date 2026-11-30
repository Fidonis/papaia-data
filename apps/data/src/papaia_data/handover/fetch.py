"""Studio reads a metric version as the viewing person (DAT-19, DAT-20; d&a 1.11, W-04).

`POST /api/v1/metrics/{id}/versions/{version}/query`, body
`{dimensions[], filters[], limit}`: Studio's gateway calls it per chart with the
viewer's token for the audience `papaia-data`; Data's own interface may call it
with its session for the direct query of the person. Data reads exactly the
metric version that is named (the version bound in the dashboard), with the
caller's exchanged token on the source (chain exchange `data-chain` for a token
from Studio), so every viewer is one source call with their own subject and
gets the numbers of their own rights. Nothing of a result is kept (F-D09).

The answer: `{metric: {id, version, title, status}, dataset: {id, version},
data_class, as_of, columns[], rows[], evidence_url, latest_version,
notices[]}`. `status` is `geprueft`, `ungeprueft` (a draft) or `veraltet`; a
withdrawn version answers 409 `DATA-VERSION-WITHDRAWN` without numbers.
`latest_version` lets Studio offer "neue Version verfügbar"; Studio moves to it
only on the owner's action (DAT-20-A1/A2). `notices` names `ungeprueft`,
`veraltet` and `neue_version` as fixed words. A decimal value is sent as text,
so no digit is lost on the way.

The body is checked at the boundary (known keys and types only, 422
`PK-INPUT-001`); dimensions and filters are checked against the metric and its
dataset by the SQL way before any call. A refusal of the source keeps its
class: no right 403 `PK-ACCESS-001` (DAT-19-A2), not reachable 503. More groups
than `limit` give no numbers at all. A read leaves no audit row of its own; the
source gateway writes one per source call with the correlation id.
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit import data_classes
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.errors import CONTENT_TYPE
from starlette.concurrency import run_in_threadpool

from papaia_data.authz import Caller
from papaia_data.definitions.api import (
    _json_body,
    _path_id,
    _path_version,
    _refusal,
    _Refused,
    _reply,
    envelope_of,
)
from papaia_data.definitions.model import DRAFT, OUTDATED, REVIEWED, WITHDRAWN, Version
from papaia_data.sources.errors import SourceError
from papaia_data.sources.sql import ROW_LIMIT, SqlAggregate, SqlSource

if TYPE_CHECKING:
    from papaia_data.app import Services

__all__ = ["OPERATION", "WITHDRAWN_CODE", "register"]

log = logging.getLogger("papaia_data.handover")

OPERATION: Final = "query_metric"
WITHDRAWN_CODE: Final = "DATA-VERSION-WITHDRAWN"
_INPUT: Final = "PK-INPUT-001"
_NOT_FOUND: Final = "PK-ACCESS-001"
_INTERNAL: Final = "PK-INTERNAL-001"
_NO_STORE: Final = {"Cache-Control": "no-store"}
_KEYS: Final = frozenset({"dimensions", "filters", "limit"})
# Review status of a version as the dashboard shows it (STU-18-A1, UXA-P05).
_SHOWN: Final = {REVIEWED: "geprueft", DRAFT: "ungeprueft", OUTDATED: "veraltet"}
_NOTICE: Final = {DRAFT: "ungeprueft", OUTDATED: "veraltet"}


def _selection(body: dict[str, Any]) -> tuple[list[Any], list[Any], int]:
    """Dimensions, filters and row limit of a request; their content is the SQL way's check."""
    if not set(body) <= _KEYS:
        raise _Refused(_INPUT, 422)
    dimensions = body.get("dimensions", [])
    filters = body.get("filters", [])
    limit = body.get("limit", ROW_LIMIT)
    if not isinstance(dimensions, list) or not isinstance(filters, list):
        raise _Refused(_INPUT, 422)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= ROW_LIMIT:
        raise _Refused(_INPUT, 422)
    return dimensions, filters, limit


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _plain(value: object) -> object:
    return str(value) if isinstance(value, Decimal) else value


def _columns(dataset: Version, metric: Version, dimensions: list[str]) -> list[dict[str, Any]]:
    value: dict[str, Any] = {
        "name": "value",
        "role": "measure",
        "aggregate": metric.content["aggregate"],
    }
    fields = {f["name"]: f for f in dataset.content["selection"]["fields"]}
    unit = fields.get(metric.content["field"] or "", {}).get("unit")
    if unit is not None:
        value["unit"] = unit
    return [*({"name": d, "role": "dimension"} for d in dimensions), value]


class Fetch:
    """The rules of the query, independent of the route."""

    def __init__(self, services: Services) -> None:
        self.store = services.store
        self.sources = services.sources
        self.sql = SqlSource(services.sources)
        self.public_url = services.public_url

    async def bound(self, metric_id: str, number: int) -> tuple[Version, Version, int]:
        """The metric version, its dataset version and the latest version of the metric."""
        metric = await self.store.version("metric", metric_id, number)
        if metric is None:
            raise _Refused(_NOT_FOUND, 404)
        if metric.status == WITHDRAWN:
            raise _Refused(WITHDRAWN_CODE, 409)
        ref = metric.content["dataset"]
        dataset = await self.store.version("dataset", ref["id"], ref["version"])
        if dataset is None:
            raise _Refused(_INTERNAL, 500)
        latest = (await self.store.history("metric", metric_id))[-1].version
        return metric, dataset, latest

    async def answer(self, request: Request, caller: Caller) -> dict[str, Any]:
        if request.url.query:
            raise _Refused(_INPUT, 422)
        metric_id = _path_id(request.path_params["metric_id"])
        number = _path_version(request.path_params["version"])
        dimensions, filters, limit = _selection(await _json_body(request))
        metric, dataset, latest = await self.bound(metric_id, number)
        result: SqlAggregate = await run_in_threadpool(
            self.sql.aggregate, caller, dataset, metric, dimensions=dimensions, filters=filters
        )
        if len(result.rows) > limit:
            # A part of the groups is a wrong picture: no numbers (d&a 1.7).
            raise _Refused(_INPUT, 422)
        # The SQL way let only allowed dimension names through.
        chosen = [str(d) for d in dimensions]
        notices = [_NOTICE[metric.status]] if metric.status in _NOTICE else []
        if latest > metric.version:
            notices.append("neue_version")
        return {
            "metric": {
                "id": metric.id,
                "version": metric.version,
                "title": metric.content["title"],
                "status": _SHOWN[metric.status],
            },
            "dataset": {"id": dataset.id, "version": dataset.version},
            # The highest class of the inputs: never below the dataset (DAT-24-A5).
            "data_class": data_classes.highest_of((metric.data_class, dataset.data_class)).id,
            "as_of": _iso(self.sources.now()),
            "columns": _columns(dataset, metric, chosen),
            "rows": [
                [*(_plain(row.dimensions[d]) for d in chosen), _plain(row.value)]
                for row in result.rows
            ],
            "evidence_url": f"{self.public_url}/metrics/{metric.id}/versions/{metric.version}",
            "latest_version": latest,
            "notices": notices,
        }


def _source_refusal(caller: Caller, refused: SourceError) -> JSONResponse:
    envelope = envelope_of(refused.code, caller.correlation_id, refused.status)
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def register(routes: FastAPI, services: Services) -> None:
    """Add the query route to the application."""
    fetch = Fetch(services)
    guard = services.access.guard(OPERATION)

    @routes.post("/api/v1/metrics/{metric_id}/versions/{version}/query")
    async def query(request: Request, caller: Caller = Depends(guard)) -> Response:  # noqa: B008
        try:
            return _reply(caller, await fetch.answer(request, caller))
        except _Refused as refused:
            return _refusal(caller, refused)
        except SourceError as refused:
            return _source_refusal(caller, refused)
        except Exception as failed:  # noqa: BLE001 - never a stack trace or a value to the caller
            log.error("metric query failed: %s", type(failed).__name__)
            return _refusal(caller, _Refused(_INTERNAL, 500))
