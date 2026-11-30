"""REST routes of datasets, metrics and analyses (DAT-02; d&a 1.20).

Per kind (`datasets`, `metrics`, `analyses`):

- `GET  /api/v1/<kind>`: the latest version of every object (analyses: own only)
- `POST /api/v1/<kind>`: create the object with version 1 (body: `id` and content)
- `GET  /api/v1/<kind>/{id}`: the history, every version with its content
- `POST /api/v1/<kind>/{id}/versions`: new version on top of `base_version`
- `GET  /api/v1/<kind>/{id}/versions/{version}`: one version, unchanged forever
- `GET  /api/v1/metrics/{id}/usages`: the caller's analysis versions that use the
  metric; analyses of anyone else are only counted (`other_usages`). The Studio
  apps bound to the metric (`dashboards`, DAT-20-A3) with title, owner and
  address: all of them for the metric's responsible person, reviewers and
  administrators, the caller's own for anyone else, the rest counted
  (`other_dashboards`)
- `POST /api/v1/metrics/{id}/versions/{version}/review`: review status of one
  metric version (DAT-03; d&a 1.4), body `{"status": ...}`:
  `entwurf -> geprueft` by a reviewer, `geprueft -> veraltet` by a reviewer or
  the responsible person, any other status `-> zurueckgezogen` by an
  administrator. While four eyes are on (platform setting, profile `kritis`
  always) the creator's own review answers 403 `DATA-REVIEW-SELF`; while off
  it goes through, marked `self_reviewed` and with `selbstfreigabe: true` in
  the audit row. A step that does not fit the current status answers 409.
  A version a Studio app is bound to is not withdrawn, whoever asks: 409
  `DATA-METRIC-IN-USE` points to its usages; "veraltet" stays possible
  (DAT-20-A6). Data has no other way to remove a metric.

A new metric may name the metric request it answers (`request_id`, d&a 1.10):
only a recipient of that open request may (404 otherwise, 409 once it has
ended), the metric must be on the requested dataset (422), and the request
ends as created right after the metric is stored (`papaia_data.tasks`).

A dataset version is at least the class its source's reading tool declares in
the platform catalog (DAT-24, d&a 1.14): a lower class answers 422
`DATA-CLASS-TOO-LOW`, nothing stored; without a class it takes the declared
one, and a tool that declares none counts as the highest class of the scale.

Every route runs the rights check of `papaia_data.authz` first. A body is JSON
with known fields only (422 `PK-INPUT-001` otherwise, nothing stored). A stale
`base_version` or an existing id answers 409 `PK-CONFLICT-001`; nothing is
overwritten. A body equal to the latest version creates no version (200).
Analyses are read and changed by the person who made them only; anyone else
gets the same 404 as for an analysis that does not exist, and usages never name
them. Known limit: analysis ids share one namespace, so creating an id someone
else already uses answers 409. Every write, also a refused or failed one,
leaves one `papaia.audit/1` row in the outbox of `data-db`: the row of a write
that went through is written in the write's own transaction, so neither
exists without the other; a refused or failed attempt gets its row in a
transaction of its own. An unexpected failure answers 500 `PK-INTERNAL-001`
without details.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.errors import CONTENT_TYPE, ErrorEnvelope, build_envelope

from papaia_data.approvals import FourEyes
from papaia_data.authz import Access, Caller
from papaia_data.definitions import model
from papaia_data.definitions.model import (
    DRAFT,
    OUTDATED,
    REVIEWED,
    WITHDRAWN,
    ClassTooLow,
    Content,
    InvalidDefinition,
    Kind,
    Ref,
    Version,
)
from papaia_data.definitions.store import (
    Conflict,
    Finish,
    InUse,
    NewVersion,
    StatusChange,
    Store,
    UnknownObject,
)
from papaia_data.tasks.rules import is_recipient, line, valid_request_id
from papaia_data.tasks.store import ANGELEGT, OFFEN, Closing, MetricRequest, TaskStore

__all__ = ["MAX_BODY", "register"]

log = logging.getLogger("papaia_data.definitions")

MAX_BODY: Final = 256 * 1024
_NO_STORE: Final = {"Cache-Control": "no-store"}
_INPUT: Final = "PK-INPUT-001"
_CONFLICT: Final = "PK-CONFLICT-001"
_NOT_FOUND: Final = "PK-ACCESS-001"
_INTERNAL: Final = "PK-INTERNAL-001"
_SELF_REVIEW: Final = "DATA-REVIEW-SELF"
IN_USE: Final = "DATA-METRIC-IN-USE"
# The class of a dataset below the class its source declares (DAT-24-A1).
CLASS_TOO_LOW: Final = "DATA-CLASS-TOO-LOW"
# A result above the class the administration admits for export (DAT-24-A4).
CLASS_EXPORT: Final = "DATA-CLASS-EXPORT"
# No build right in Studio (d&a 1.10 step 5, RE-77): Data's own page shows its
# message; the envelope keeps the class of an access refusal.
BUILD_RIGHT: Final = "DATA-BUILD-RIGHT"
# Module codes of Data that the kit's code list does not name yet, with the kit
# code of their class: the envelope keeps the kit's class, status and texts.
_MODULE_CODES: Final = {
    IN_USE: "PK-CONFLICT-001",
    "DATA-VERSION-WITHDRAWN": "PK-CONFLICT-001",
    CLASS_TOO_LOW: _INPUT,
    CLASS_EXPORT: "PK-CLASS-001",
    BUILD_RIGHT: "PK-ACCESS-001",
}
# Roles that see every Studio app bound to a metric (DAT-20-A3).
_SEE_ALL_APPS: Final = frozenset({"data-reviewer", "data-admin"})
# Display name of the role the refusal of an own review asks for (UXA-P06).
_REVIEWER_NAME: Final = "Data-Prüfer"
# Statuses each target status may be reached from (d&a 1.4).
_STEPS_FROM: Final[dict[str, frozenset[str]]] = {
    REVIEWED: frozenset({DRAFT}),
    OUTDATED: frozenset({REVIEWED}),
    WITHDRAWN: frozenset({DRAFT, REVIEWED, OUTDATED}),
}
_PLURAL: Final[dict[Kind, str]] = {
    "dataset": "datasets",
    "metric": "metrics",
    "analysis": "analyses",
}
_CONTENT: Final[dict[Kind, Callable[[Mapping[str, Any]], Content]]] = {
    "dataset": model.dataset_content,
    "metric": model.metric_content,
    "analysis": model.analysis_content,
}


class _Refused(Exception):  # noqa: N818 - carries the answer of a refused request
    def __init__(self, code: str, status: int, params: Mapping[str, str] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.params = params


def _reply(caller: Caller, body: object, status: int = 200) -> JSONResponse:
    headers = {**_NO_STORE, CORRELATION_HEADER: caller.correlation_id}
    return JSONResponse(body, status_code=status, headers=headers)


def envelope_of(
    code: str, correlation_id: str, status: int, params: Mapping[str, str] | None = None
) -> ErrorEnvelope:
    """The `error.v1` envelope of a code, also of a module code the kit does not list yet."""
    base = _MODULE_CODES.get(code)
    if base is None:
        return build_envelope(code, correlation_id=correlation_id, status=status, params=params)
    built = build_envelope(base, correlation_id=correlation_id, status=status, params=params)
    return dataclasses.replace(built, code=code)


def _refusal(caller: Caller, refused: _Refused) -> JSONResponse:
    envelope = envelope_of(refused.code, caller.correlation_id, refused.status, refused.params)
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def _invalid() -> _Refused:
    return _Refused(_INPUT, 422)


def _not_found() -> _Refused:
    return _Refused(_NOT_FOUND, 404)


def _reject_constant(name: str) -> object:
    raise ValueError(f"constant {name} is not JSON")


async def _json_body(request: Request) -> dict[str, Any]:
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media != "application/json" or request.url.query:
        raise _invalid()
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_BODY):
        raise _invalid()
    # Read chunk by chunk: a body without Content-Length stops at the limit.
    received = bytearray()
    async for chunk in request.stream():
        received += chunk
        if len(received) > MAX_BODY:
            raise _invalid()
    raw = bytes(received)
    try:
        body = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        raise _invalid() from None
    if not isinstance(body, dict):
        raise _invalid()
    return body


def _path_id(value: str) -> str:
    try:
        return model.object_id(value)
    except InvalidDefinition:
        raise _invalid() from None


def _path_version(value: str) -> int:
    if not value.isascii() or not value.isdigit() or len(value) > 10:  # noqa: PLR2004
        raise _invalid()
    try:
        return model.version_number(int(value))
    except InvalidDefinition:
        raise _invalid() from None


def _no_query(request: Request) -> None:
    if request.url.query:
        raise _invalid()


# The `data_class_max` the catalog declares for a source's reading tool, None
# when it declares none (`SourceCatalog.declared_class`).
type DeclaredClass = Callable[[str, str], str | None]


class Definitions:
    """The rules of the routes, independent of HTTP."""

    def __init__(self, store: Store, declared: DeclaredClass) -> None:
        self.store = store
        self.declared = declared

    async def _referred(self, kind: Kind, ref: Ref, where: str) -> Version:
        found = await self.store.version(kind, ref.id, ref.version)
        if found is None:
            raise InvalidDefinition(where, "unknown_version")
        return found

    async def prepare(self, kind: Kind, body: Mapping[str, Any], caller: Caller) -> NewVersion:
        """Check a body completely, including the versions it refers to."""
        content = _CONTENT[kind](body)
        if kind == "dataset":
            source = content["source"]
            declared = self.declared(source["catalog_id"], source["operation"])
            return NewVersion(content, model.check_dataset(content, declared), caller.sub)
        if kind == "metric":
            (ref,) = model.dataset_refs(content)
            dataset = await self._referred("dataset", ref, "dataset")
            model.check_metric(content, dataset)
            return NewVersion(content, content["data_class"], caller.sub, (ref,))
        refs = model.metric_refs(content)
        metrics = [
            await self._referred("metric", ref, f"metrics[{i}]") for i, ref in enumerate(refs)
        ]
        datasets: dict[Ref, Version] = {}
        for metric in metrics:
            (dataset_ref,) = model.dataset_refs(metric.content)
            if dataset_ref not in datasets:
                datasets[dataset_ref] = await self._referred("dataset", dataset_ref, "metrics")
        data_class = model.check_analysis(content, metrics, datasets)
        return NewVersion(content, data_class, caller.sub, tuple(refs))

    async def owned_history(self, kind: Kind, object_id: str, caller: Caller) -> list[Version]:
        history = await self.store.history(kind, object_id)
        if not history or (kind == "analysis" and history[0].responsible_sub != caller.sub):
            raise _not_found()
        return history


def _split(body: dict[str, Any], key: str) -> tuple[object, dict[str, Any]]:
    if key not in body:
        raise InvalidDefinition(key, "required")
    rest = dict(body)
    return rest.pop(key), rest


def register(  # noqa: PLR0913, PLR0917 - the services the routes work with
    routes: FastAPI,
    store: Store,
    access: Access,
    four_eyes: FourEyes,
    tasks: TaskStore,
    declared: DeclaredClass,
) -> None:
    """Add the routes of the three kinds and the review of metrics to the application."""
    definitions = Definitions(store, declared)
    for kind in model.KINDS:
        _register_kind(routes, definitions, access, kind, tasks)
    _register_review(routes, store, access, four_eyes)
    _register_usages(routes, definitions, access)


async def _write(
    access: Access,
    caller: Caller,
    operation: str,
    ref: tuple[Kind, str | None],
    action: Callable[[Finish], Awaitable[tuple[int, Version]]],
    *,
    detail: Mapping[str, Any] | None = None,
) -> Response:
    """Run a write and leave exactly one audit row, whatever the outcome.

    The action hands `finish` to the store, which writes the row of a write
    that went through inside its transaction. A write that changed nothing
    (200) and every refusal get their row in a transaction of their own. A
    refusal with 403 is `denied`, every other refusal `error`. `detail` is
    filled by the action and goes into the row of a write that went through.
    """
    kind, object_id = ref
    written = False

    def row(
        result: str, *, version: Version | None = None, code: str | None = None
    ) -> dict[str, Any]:
        shown = f"{version.id}@{version.version}" if version else object_id
        return access.row(
            caller,
            operation,
            result=result,
            object_ref=None if shown is None else {"type": kind, "id": shown},
            data_class=version.data_class if version else None,
            error_code=code,
            detail=detail if version else None,
        )

    async def finish(conn: Any, version: Version) -> None:
        nonlocal written
        await access.trail.append(conn, row("allowed", version=version))
        written = True

    try:
        status, version = await action(finish)
    except ClassTooLow:
        refused = _Refused(CLASS_TOO_LOW, 422)
    except InvalidDefinition:
        refused = _invalid()
    except _Refused as raised:
        refused = raised
    except Conflict:
        refused = _Refused(_CONFLICT, 409)
    except UnknownObject:
        refused = _not_found()
    except InUse:
        refused = _Refused(IN_USE, 409)
    except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
        # The type only: a driver message can quote stored values.
        log.error("definition write %s failed: %s", operation, type(failed).__name__)
        refused = _Refused(_INTERNAL, 500)
    else:
        if not written:
            await access.trail.record(row("allowed", version=version))
        return _reply(caller, version.to_dict(), status)
    result = "denied" if refused.status == 403 else "error"  # noqa: PLR2004
    await access.trail.record(row(result, code=refused.code))
    return _refusal(caller, refused)


def _register_kind(
    routes: FastAPI, definitions: Definitions, access: Access, kind: Kind, tasks: TaskStore
) -> None:
    _register_reads(routes, definitions, access, kind)
    _register_writes(routes, definitions, access, kind, tasks)


async def _answered_request(
    tasks: TaskStore, raw: object, new: NewVersion, caller: Caller
) -> MetricRequest:
    """The open request a new metric answers; the caller must be one of its recipients."""
    request_id = valid_request_id(raw)
    if request_id is None:
        raise InvalidDefinition("request_id", "request_id_expected")
    found = await tasks.request(request_id)
    if found is None or not is_recipient(found, caller):
        raise _not_found()
    if found.state != OFFEN:
        raise Conflict(request_id)
    if new.refs[0].id != found.dataset_id:
        raise InvalidDefinition("dataset", "not_the_requested_dataset")
    return found


async def _end_request(
    tasks: TaskStore, request: MetricRequest, metric_id: str, caller: Caller
) -> None:
    name = line(caller.display_name) if caller.display_name else None
    closing = Closing(ANGELEGT, caller.sub, name or None, metric_id=metric_id)
    try:
        await tasks.close_request(request.id, closing)
    except Conflict:
        # Another recipient ended it meanwhile; the metric stays, as any other.
        log.info("metric request ended meanwhile: request=%s", request.id)


def _register_writes(
    routes: FastAPI, definitions: Definitions, access: Access, kind: Kind, tasks: TaskStore
) -> None:
    plural = _PLURAL[kind]
    create_guard = access.guard(f"create_{kind}")
    version_guard = access.guard(f"create_{kind}_version")
    store = definitions.store

    @routes.post(f"/api/v1/{plural}", status_code=201)
    async def create(request: Request, caller: Caller = Depends(create_guard)) -> Response:  # noqa: B008
        async def action(finish: Finish) -> tuple[int, Version]:
            raw_id, body = _split(await _json_body(request), "id")
            object_id = model.object_id(raw_id)
            answers = kind == "metric" and "request_id" in body
            asked = body.pop("request_id") if answers else None
            new = await definitions.prepare(kind, body, caller)
            answered = await _answered_request(tasks, asked, new, caller) if answers else None
            created = await store.create(kind, object_id, new, audit=finish)
            if answered is not None:
                await _end_request(tasks, answered, object_id, caller)
            return 201, created

        return await _write(access, caller, f"create_{kind}", (kind, None), action)

    @routes.post(f"/api/v1/{plural}/{{{kind}_id}}/versions", status_code=201)
    async def new_version(
        request: Request,
        caller: Caller = Depends(version_guard),  # noqa: B008
    ) -> Response:
        try:
            object_id: str | None = model.object_id(request.path_params[f"{kind}_id"])
        except InvalidDefinition:
            object_id = None

        async def action(finish: Finish) -> tuple[int, Version]:
            if object_id is None:
                raise _invalid()
            raw_base, body = _split(await _json_body(request), "base_version")
            base = model.version_number(raw_base, "base_version")
            latest = (await definitions.owned_history(kind, object_id, caller))[-1]
            if latest.version != base:
                raise Conflict(object_id)
            new = await definitions.prepare(kind, body, caller)
            if new.content == latest.content and new.data_class == latest.data_class:
                return 200, latest
            return 201, await store.add_version(kind, object_id, base, new, audit=finish)

        operation = f"create_{kind}_version"
        return await _write(access, caller, operation, (kind, object_id), action)


def _register_reads(routes: FastAPI, definitions: Definitions, access: Access, kind: Kind) -> None:
    plural = _PLURAL[kind]
    base, item = f"/api/v1/{plural}", f"/api/v1/{plural}/{{{kind}_id}}"
    list_guard = access.guard(f"list_{plural}")
    read_guard = access.guard(f"read_{kind}")
    read_version_guard = access.guard(f"read_{kind}_version")
    store = definitions.store

    @routes.get(base)
    async def list_latest(request: Request, caller: Caller = Depends(list_guard)) -> Response:  # noqa: B008
        try:
            _no_query(request)
        except _Refused as refused:
            return _refusal(caller, refused)
        owner = caller.sub if kind == "analysis" else None
        found = await store.latest(kind, responsible=owner)
        return _reply(caller, {plural: [v.to_dict() for v in found]})

    @routes.get(item)
    async def read(request: Request, caller: Caller = Depends(read_guard)) -> Response:  # noqa: B008
        try:
            _no_query(request)
            object_id = _path_id(request.path_params[f"{kind}_id"])
            history = await definitions.owned_history(kind, object_id, caller)
        except _Refused as refused:
            return _refusal(caller, refused)
        return _reply(
            caller,
            {
                "kind": kind,
                "id": object_id,
                "responsible_sub": history[-1].responsible_sub,
                "latest_version": history[-1].version,
                "versions": [v.to_dict() for v in history],
            },
        )

    @routes.get(f"{item}/versions/{{version}}")
    async def read_version(
        request: Request,
        caller: Caller = Depends(read_version_guard),  # noqa: B008
    ) -> Response:
        try:
            _no_query(request)
            object_id = _path_id(request.path_params[f"{kind}_id"])
            number = _path_version(request.path_params["version"])
            found = await store.version(kind, object_id, number)
            if found is None or (kind == "analysis" and found.responsible_sub != caller.sub):
                raise _not_found()
        except _Refused as refused:
            return _refusal(caller, refused)
        return _reply(caller, found.to_dict())


def _may_set(caller: Caller, version: Version, status: str) -> bool:
    """Whether the caller's roles allow the step to `status` (d&a 1.4)."""
    if status == REVIEWED:
        return "data-reviewer" in caller.roles
    if status == OUTDATED:
        return "data-reviewer" in caller.roles or caller.sub == version.responsible_sub
    return "data-admin" in caller.roles


def _register_review(routes: FastAPI, store: Store, access: Access, four_eyes: FourEyes) -> None:
    guard = access.guard("review_metric")

    @routes.post("/api/v1/metrics/{metric_id}/versions/{version}/review")
    async def review(request: Request, caller: Caller = Depends(guard)) -> Response:  # noqa: B008
        try:
            object_id: str | None = _path_id(request.path_params["metric_id"])
            number: int | None = _path_version(request.path_params["version"])
        except _Refused:
            object_id = number = None
        detail: dict[str, Any] = {}

        async def action(finish: Finish) -> tuple[int, Version]:
            if object_id is None or number is None:
                raise _invalid()
            status = model.review_status(await _json_body(request))
            found = await store.version("metric", object_id, number)
            if found is None:
                raise _not_found()
            if status == WITHDRAWN and await store.dashboards(object_id, number):
                # Before the role: whoever tries learns that only "veraltet" is left.
                raise InUse(object_id)
            if not _may_set(caller, found, status):
                raise _Refused(_NOT_FOUND, 403)
            if found.status not in _STEPS_FROM[status]:
                raise Conflict(object_id)
            self_review = False
            if status == REVIEWED:
                decision = four_eyes.decide(submitter=found.created_by, approver=caller.sub)
                if not decision.allowed:
                    raise _Refused(_SELF_REVIEW, 403, {"role": _REVIEWER_NAME})
                self_review = decision.self_approval
                detail.update(decision.audit_detail)
            change = StatusChange(found.status, status, caller.sub, self_review)
            return 200, await store.set_status("metric", object_id, number, change, audit=finish)

        shown = object_id if number is None else f"{object_id}@{number}"
        return await _write(
            access, caller, "review_metric", ("metric", shown), action, detail=detail
        )


def _register_usages(routes: FastAPI, definitions: Definitions, access: Access) -> None:
    guard = access.guard("read_metric_usages")

    @routes.get("/api/v1/metrics/{metric_id}/usages")
    async def usages(request: Request, caller: Caller = Depends(guard)) -> Response:  # noqa: B008
        try:
            _no_query(request)
            object_id = _path_id(request.path_params["metric_id"])
            history = await definitions.owned_history("metric", object_id, caller)
        except _Refused as refused:
            return _refusal(caller, refused)
        found = await definitions.store.usages(object_id, responsible=caller.sub)
        apps = await definitions.store.dashboards(object_id)
        every = caller.sub == history[-1].responsible_sub or bool(caller.roles & _SEE_ALL_APPS)
        shown = [a for a in apps if every or a.owner_sub == caller.sub]
        return _reply(
            caller,
            {
                "metric": object_id,
                "usages": [u.to_dict() for u in found.own],
                "other_usages": found.others,
                "dashboards": [a.to_dict() for a in shown],
                "other_dashboards": len(apps) - len(shown),
            },
        )
