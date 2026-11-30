"""Data's part of the platform inventory in `papaia.inventory/1` (OPS-24-A1; GV-16, GV-17).

`GET /api/v1/inventory`, for `data-admin` only and checked on every request,
answers one item per metric (`data:metric:<id>`, the latest version):

- `title`, `version`, `state` from the review status (`STATES`);
- `owner_sub`: the responsible person of the metric;
- `catalog_entries`: the source of its dataset version (catalog id, reading
  operation, effect `read`); Data only reads;
- `max_data_class`: the class of the metric version;
- `shared_with`: no groups, no persons; a metric is read by every holder of a
  Data role, Data has no sharing of its own;
- `service_accounts`: none; Data calls a source with the person's exchanged
  token, never with an account of its own;
- `created_at`: the day of version 1;
- `flags`: none that Data can compute: a metric only reads, so no deputy is
  required; Data keeps neither the last use nor the state of a person. The
  manager adds what it knows when it merges the parts.

No content leaves: no description, no synonym, no field, no filter value.
Items are sorted by id; the checksum covers the canonical JSON of the
document. The document is checked against the kit's schema before it leaves;
a document that fails, or a metric that does not name exactly one dataset
version, is not served (500 `PK-INTERNAL-001`). A read writes no audit row.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from jsonschema import Draft202012Validator
from papaia_kit import schemas_dir
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.errors import CONTENT_TYPE, build_envelope
from referencing import Registry

from papaia_data.authz import Access, Caller
from papaia_data.definitions import model
from papaia_data.definitions.model import Version
from papaia_data.definitions.store import Store

__all__ = ["FORMAT", "STATES", "InventoryError", "document", "items", "register"]

log = logging.getLogger("papaia_data.inventory")

FORMAT: Final = "papaia.inventory/1"
# Review status of a definition version (d&a 1.4) -> state of the inventory.
STATES: Final = {
    "entwurf": "entwurf",
    "geprueft": "geprüft",
    "veraltet": "stillgelegt",
    "zurueckgezogen": "stillgelegt",
}
_NO_STORE: Final = {"Cache-Control": "no-store"}


def _validator() -> Draft202012Validator:
    path = schemas_dir() / "inventory.v1.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    # A registry of its own: no reference outside the schema is ever fetched.
    return Draft202012Validator(schema, registry=Registry())


_SCHEMA: Final = _validator()


class InventoryError(RuntimeError):
    """The document cannot be built or fails the kit's schema; it is not served."""


def metric_item(metric: Version, created: date, source: Version | None) -> dict[str, Any]:
    """The inventory item of the latest version of one metric."""
    entries = []
    if source is not None:
        origin = source.content["source"]
        entries.append(
            {
                "catalog_id": origin["catalog_id"],
                "operations": [origin["operation"]],
                "effect": "read",
            }
        )
    return {
        "id": f"data:metric:{metric.id}",
        "kind": "metric",
        "module": "data",
        "title": metric.content["title"],
        "version": str(metric.version),
        "state": STATES[metric.status],
        "owner_sub": metric.responsible_sub,
        "shared_with": {"groups": [], "persons": 0},
        "catalog_entries": entries,
        "max_data_class": metric.data_class,
        "service_accounts": [],
        "created_at": created.isoformat(),
        "flags": [],
    }


def _dataset_ref(metric: Version) -> model.Ref:
    """The one dataset version a stored metric builds on; InventoryError otherwise."""
    try:
        refs = model.dataset_refs(metric.content)
    except (KeyError, TypeError, ValueError):
        refs = []
    if len(refs) != 1:
        # The id only; never the content of the metric.
        raise InventoryError(f"metric {metric.id} does not name exactly one dataset version")
    return refs[0]


async def items(store: Store) -> list[dict[str, Any]]:
    result = []
    for metric in await store.latest("metric"):
        history = await store.history("metric", metric.id)
        ref = _dataset_ref(metric)
        source = await store.version("dataset", ref.id, ref.version)
        result.append(metric_item(metric, history[0].created_at.astimezone(UTC).date(), source))
    return result


def _checksum(body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def document(found: Sequence[dict[str, Any]], today: date) -> dict[str, Any]:
    """The full document of Data's part; InventoryError when the schema refuses it."""
    body: dict[str, Any] = {
        "format": FORMAT,
        "generated_on": today.isoformat(),
        "sources": [{"module": "data", "status": "erreichbar"}],
        "items": sorted(found, key=lambda item: str(item.get("id", "")).encode("utf-8")),
    }
    body["checksum"] = _checksum(body)
    errors = sorted(_SCHEMA.iter_errors(body), key=lambda e: list(e.absolute_path))
    if errors:
        # The path of the first failure only; never a value.
        where = "/".join(str(part) for part in errors[0].absolute_path)
        raise InventoryError(f"inventory refused by the schema at /{where}")
    return body


def _refusal(caller: Caller, code: str, status: int) -> JSONResponse:
    envelope = build_envelope(code, correlation_id=caller.correlation_id, status=status)
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def register(routes: FastAPI, store: Store, access: Access) -> None:
    guard = access.guard("read_inventory")

    @routes.get("/api/v1/inventory")
    async def inventory(request: Request, caller: Caller = Depends(guard)) -> Response:  # noqa: B008
        if request.url.query:
            return _refusal(caller, "PK-INPUT-001", 422)
        today = datetime.fromtimestamp(access.now(), UTC).date()
        try:
            body = document(await items(store), today)
        except InventoryError as refused:
            log.error("%s", refused)
            return _refusal(caller, "PK-INTERNAL-001", 500)
        return JSONResponse(body, headers={**_NO_STORE, CORRELATION_HEADER: caller.correlation_id})
