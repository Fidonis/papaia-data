"""Metrics as building blocks of the catalog (DAT-14; d&a 1.12, F-D12).

The manifest entry `data.metrics` (`deploy/papaia-addon/papaia-app.yaml`)
declares these read operations with input and output schema; the routes here
serve them under the same names:

- `find_dataset` ("Datensatz finden"), `GET /api/v1/catalog/datasets?query=<text>`: the latest
  version of every dataset whose title or a synonym contains the text
  (case-insensitive), at most `MAX_DATASETS`, sorted by id
- `list_metrics` ("Kennzahlen auflisten"), `GET /api/v1/catalog/datasets/{dataset_id}/metrics`:
  the latest version of every metric built on the dataset, with review status
  and allowed dimensions

Both answer names and definitions only, never a value of a source. The rights
check of `papaia_data.authz` runs first, with the catalog id of the entry; the
entry admits persons only, so a token without a person as subject (service
account) ends with 403 before the store is read (DAT-14-A5). The input is
checked next: exactly the declared parameters, nothing else (422
`PK-INPUT-001`). Reads leave no audit row, as every read of the definitions.
"""

from __future__ import annotations

import re
from typing import Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.errors import CONTENT_TYPE, build_envelope

from papaia_data.authz import METRICS_ENTRY, Access, Caller
from papaia_data.definitions.model import Version
from papaia_data.definitions.store import Store

__all__ = ["FIND_DATASET", "LIST_METRICS", "MAX_DATASETS", "MAX_QUERY", "register"]

# Operation names as in the manifest; unique within the entry `data.metrics`.
FIND_DATASET: Final = "find_dataset"
LIST_METRICS: Final = "list_metrics"
MAX_DATASETS: Final = 50
MAX_QUERY: Final = 120
_NO_STORE: Final = {"Cache-Control": "no-store"}
_INPUT: Final = "PK-INPUT-001"
_NOT_FOUND: Final = "PK-ACCESS-001"
_DATASET_ID: Final = re.compile(r"[a-z0-9-]{1,64}")
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")


class _Refused(Exception):  # noqa: N818 - carries the answer of a refused request
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _reply(caller: Caller, body: object) -> JSONResponse:
    return JSONResponse(body, headers={**_NO_STORE, CORRELATION_HEADER: caller.correlation_id})


def _refusal(caller: Caller, refused: _Refused) -> JSONResponse:
    envelope = build_envelope(
        refused.code, correlation_id=caller.correlation_id, status=refused.status
    )
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def _invalid() -> _Refused:
    return _Refused(_INPUT, 422)


def search_text(request: Request) -> str:
    """The one parameter `query`: 1 to `MAX_QUERY` characters, not padded, no control."""
    items = request.query_params.multi_items()
    if len(items) != 1 or items[0][0] != "query":
        raise _invalid()
    text = items[0][1]
    if not text or len(text) > MAX_QUERY or text != text.strip() or _CONTROL.search(text):
        raise _invalid()
    return text


def dataset_id(request: Request) -> str:
    """The path parameter `dataset_id`; no query parameter at all."""
    value = request.path_params["dataset_id"]
    if request.url.query or not _DATASET_ID.fullmatch(value):
        raise _invalid()
    return str(value)


def _matches(version: Version, needle: str) -> bool:
    content = version.content
    names = [content["title"], *content.get("synonyms", [])]
    return any(needle in name.casefold() for name in names)


async def find_datasets(store: Store, text: str) -> dict[str, Any]:
    needle = text.casefold()
    found = [v for v in await store.latest("dataset") if _matches(v, needle)]
    found.sort(key=lambda v: v.id)
    return {
        "datasets": [
            {
                "id": v.id,
                "version": v.version,
                "title": v.content["title"],
                "data_class": v.data_class,
            }
            for v in found[:MAX_DATASETS]
        ],
        "truncated": len(found) > MAX_DATASETS,
    }


async def list_metrics(store: Store, object_id: str) -> dict[str, Any] | None:
    """The metrics of a dataset; None when the dataset does not exist."""
    if not await store.history("dataset", object_id):
        return None
    metrics = [m for m in await store.latest("metric") if m.content["dataset"]["id"] == object_id]
    metrics.sort(key=lambda m: m.id)
    return {
        "dataset_id": object_id,
        "metrics": [
            {
                "id": m.id,
                "version": m.version,
                "title": m.content["title"],
                "status": m.status,
                "dimensions": list(m.content["dimensions_allowed"]),
            }
            for m in metrics
        ],
    }


def register(routes: FastAPI, store: Store, access: Access) -> None:
    """Add the routes of the operations of `data.metrics` to the application."""
    find_guard = access.guard(FIND_DATASET, METRICS_ENTRY)
    list_guard = access.guard(LIST_METRICS, METRICS_ENTRY)

    @routes.get("/api/v1/catalog/datasets")
    async def find(request: Request, caller: Caller = Depends(find_guard)) -> Response:  # noqa: B008
        try:
            text = search_text(request)
        except _Refused as refused:
            return _refusal(caller, refused)
        return _reply(caller, await find_datasets(store, text))

    @routes.get("/api/v1/catalog/datasets/{dataset_id}/metrics")
    async def metrics(request: Request, caller: Caller = Depends(list_guard)) -> Response:  # noqa: B008
        try:
            object_id = dataset_id(request)
            answer = await list_metrics(store, object_id)
            if answer is None:
                raise _Refused(_NOT_FOUND, 404)
        except _Refused as refused:
            return _refusal(caller, refused)
        return _reply(caller, answer)
