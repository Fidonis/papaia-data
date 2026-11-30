"""Data as a task source of "Meine Aufgaben", and the metric requests behind it.

Task source (kit `contract/tasks.md`, `papaia.task-item/1`; PLT-81, RE-71):

- `GET /api/v1/me/tasks`: the calling person's open tasks in Data
- `GET /api/v1/me/tasks/summary`: their count and a revision of the list

Both routes take a person's bearer token of `papaia-me`, `flow-console` or
`papaia-studio-gateway` only (`authz.TASK_CALLERS`) and answer the person of
the token, from nowhere else: no query parameter is accepted. The items are
pending reviews (`kpi_review`, for persons with `data-reviewer`; while four
eyes are on, not one's own version), metric requests (`kpi_request`, for their
recipients, `papaia_data.tasks.rules`) and the notice of an ended request
(`kpi_request_answered`, for the requester until the project is saved again).
An item carries ids, names and the title; never a question text, a value or a
way to decide. Nothing is due at a time, so `overdue` is 0.

Metric requests (d&a 1.10 step 3, 1.20):

- `POST /api/v1/projects/{project_id}/metric-request`: the owner of the
  project asks for a metric of a dataset (body `dataset_id`, optionally
  `metric_id` when it is about an existing metric); the project waits
  (`wartet_auf_kennzahl`).
- `POST /api/v1/metric-requests/{request_id}/refuse`: a recipient refuses it
  with a reason (one line, at most 200 characters).
- Creating a metric with `request_id` (`papaia_data.definitions.api`) ends
  it as created.

Every write, also a refused one, hands one `papaia.audit/1` row with the
correlation id to the audit sink; the row names the request by id, never the
reason or a title. A request the caller may not see answers 404 as if it did
not exist.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.tasks import FORMAT

from papaia_data.approvals import FourEyes
from papaia_data.authz import ME_CATALOG_ID, Access, Caller
from papaia_data.definitions import model
from papaia_data.definitions.api import (
    _invalid,
    _json_body,
    _not_found,
    _refusal,
    _Refused,
    _reply,
)
from papaia_data.definitions.model import InvalidDefinition
from papaia_data.definitions.store import Conflict, Store, UnknownObject
from papaia_data.tasks.rules import (
    MAX_LINE,
    is_recipient,
    line,
    new_request_id,
    valid_request_id,
)
from papaia_data.tasks.store import (
    ABGELEHNT,
    ANGELEGT,
    OFFEN,
    Closing,
    MetricRequest,
    NewRequest,
    PendingReview,
    TaskStore,
)

__all__ = ["TASKS", "TASK_SUMMARY", "TaskSource", "register"]

log = logging.getLogger("papaia_data.tasks")

TASKS: Final = "/api/v1/me/tasks"
TASK_SUMMARY: Final = "/api/v1/me/tasks/summary"
MAX_TASKS: Final = 2000
SOURCE: Final = "data"
_CONFLICT: Final = "PK-CONFLICT-001"
_INTERNAL: Final = "PK-INTERNAL-001"


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(de: str, en: str) -> dict[str, str]:
    return {"de": line(de), "en": line(en)}


def _review_item(pending: PendingReview) -> dict[str, Any]:
    title, number = line(pending.title, 120), pending.version
    return {
        "format": FORMAT,
        "id": f"data:review:metric:{pending.metric_id}:{number}",
        "source": SOURCE,
        "kind": "kpi_review",
        "title": _text(
            f"Kennzahl prüfen: {title} (Version {number})",
            f"Review metric: {title} (version {number})",
        ),
        "subject": line(pending.title),
        "href": f"/reviews?metric={pending.metric_id}&version={number}",
        "due_at": None,
        "created_at": _timestamp(pending.created_at),
        "ref": {"metric_id": pending.metric_id, "version": number},
    }


def _request_item(request: MetricRequest) -> dict[str, Any]:
    project = line(request.project_title, 120)
    de, en = f"Kennzahl angefragt: {project}", f"Metric requested: {project}"
    if request.requester_name:
        name = line(request.requester_name, 60)
        de, en = f"{de} – von {name}", f"{en} – by {name}"
    return {
        "format": FORMAT,
        "id": f"data:request:{request.id}",
        "source": SOURCE,
        "kind": "kpi_request",
        "title": _text(de, en),
        "subject": line(request.dataset_title),
        "href": f"/projects/{request.project_id}",
        "due_at": None,
        "created_at": _timestamp(request.created_at),
        "ref": {"request_id": request.id, "dataset_id": request.dataset_id},
    }


def _notice_item(request: MetricRequest) -> dict[str, Any]:
    if request.state == ANGELEGT:
        metric = line(request.created_metric_title or request.created_metric_id or "", 120)
        title = _text(f"Kennzahl {metric} ist angelegt.", f"Metric {metric} has been created.")
    elif request.closed_by_name:
        name, reason = line(request.closed_by_name, 60), request.reason or ""
        title = _text(
            f"{name} legt die Kennzahl nicht an: {reason}",
            f"{name} will not create the metric: {reason}",
        )
    else:
        reason = request.reason or ""
        title = _text(
            f"Die Kennzahl wird nicht angelegt: {reason}",
            f"The metric will not be created: {reason}",
        )
    closed = request.closed_at or request.created_at
    return {
        "format": FORMAT,
        "id": f"data:notice:{request.id}",
        "source": SOURCE,
        "kind": "kpi_request_answered",
        "title": title,
        "subject": line(request.project_title),
        "href": f"/projects/{request.project_id}",
        "due_at": None,
        "created_at": _timestamp(closed),
        "ref": {"request_id": request.id},
    }


class TaskSource:
    """The items of one person, decided on the server from the verified caller."""

    def __init__(self, tasks: TaskStore, four_eyes: FourEyes) -> None:
        self.tasks = tasks
        self.four_eyes = four_eyes

    async def items(self, caller: Caller) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        if "data-reviewer" in caller.roles:
            for pending in await self.tasks.pending_reviews():
                decision = self.four_eyes.decide(submitter=pending.created_by, approver=caller.sub)
                if decision.allowed:
                    found.append(_review_item(pending))
        for request in await self.tasks.open_requests():
            if is_recipient(request, caller):
                found.append(_request_item(request))
        found.extend(_notice_item(r) for r in await self.tasks.notices(caller.sub))
        # Newest first, then by id: one order for the list and its revision.
        found.sort(key=lambda item: item["id"])
        found.sort(key=lambda item: item["created_at"], reverse=True)
        return found[:MAX_TASKS]


def _revision(sub: str, items: list[dict[str, Any]]) -> str:
    canonical = json.dumps([sub, items], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _no_query(request: Request) -> None:
    if request.url.query:
        raise _invalid()


async def _audited(
    access: Access,
    caller: Caller,
    operation: str,
    request_id: str | None,
    action: Callable[[], Awaitable[tuple[int, dict[str, Any]]]],
) -> Response:
    """Run a write; one audit row whatever the outcome, as for the definitions."""
    ref = {"type": "metric_request", "id": request_id or "unknown"}
    try:
        status, answer = await action()
    except InvalidDefinition:
        refused = _invalid()
    except _Refused as raised:
        refused = raised
    except Conflict:
        refused = _Refused(_CONFLICT, 409)
    except UnknownObject:
        refused = _not_found()
    except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
        log.error("metric request %s failed: %s", operation, type(failed).__name__)
        refused = _Refused(_INTERNAL, 500)
    else:
        ref["id"] = answer["id"]
        await access.record(caller, operation, object_ref=ref)
        return _reply(caller, answer, status)
    result = "denied" if refused.status == 403 else "error"  # noqa: PLR2004
    await access.record(caller, operation, result=result, object_ref=ref, error_code=refused.code)
    return _refusal(caller, refused)


def _strict(body: dict[str, Any], required: set[str], optional: set[str]) -> None:
    if not required <= body.keys() or not body.keys() <= required | optional:
        raise _invalid()


def _reason(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or value != value.strip()
        or len(value) > MAX_LINE
        or line(value) != value
    ):
        raise _invalid()
    return value


def _answer(request: MetricRequest) -> dict[str, Any]:
    return {
        "id": request.id,
        "project_id": request.project_id,
        "dataset_id": request.dataset_id,
        "metric_id": request.metric_id,
        "state": request.state,
        "recipient": "dataset_responsible" if request.metric_id is None else "metric_responsible",
        "created_at": _timestamp(request.created_at),
        "closed_at": None if request.closed_at is None else _timestamp(request.closed_at),
    }


async def _new_request(
    definitions: Store, project_id: str, body: dict[str, Any], caller: Caller
) -> NewRequest:
    _strict(body, {"dataset_id"}, {"metric_id"})
    dataset_id = model.object_id(body["dataset_id"], "dataset_id")
    if not await definitions.history("dataset", dataset_id):
        raise _invalid()
    metric_id = body.get("metric_id")
    if metric_id is not None:
        metric_id = model.object_id(metric_id, "metric_id")
        history = await definitions.history("metric", metric_id)
        if not history or model.dataset_refs(history[-1].content)[0].id != dataset_id:
            raise _invalid()
    name = line(caller.display_name) if caller.display_name else None
    return NewRequest(project_id, caller.sub, name or None, dataset_id, metric_id)


def register(
    app: FastAPI, tasks: TaskStore, definitions: Store, access: Access, four_eyes: FourEyes
) -> None:
    """Add the task routes and the routes of the metric requests."""
    source = TaskSource(tasks, four_eyes)
    read_guard = access.guard("me_read_tasks", ME_CATALOG_ID)
    summary_guard = access.guard("me_read_task_summary", ME_CATALOG_ID)

    @app.get(TASKS)
    async def read_tasks(request: Request, caller: Caller = Depends(read_guard)) -> Response:  # noqa: B008
        try:
            _no_query(request)
        except _Refused as refused:
            return _refusal(caller, refused)
        return _reply(caller, {"format": FORMAT, "tasks": await source.items(caller)})

    @app.get(TASK_SUMMARY)
    async def read_summary(request: Request, caller: Caller = Depends(summary_guard)) -> Response:  # noqa: B008
        try:
            _no_query(request)
        except _Refused as refused:
            return _refusal(caller, refused)
        items = await source.items(caller)
        body = {"open": len(items), "overdue": 0, "revision": _revision(caller.sub, items)}
        return JSONResponse(
            body, headers={"Cache-Control": "no-store", CORRELATION_HEADER: caller.correlation_id}
        )

    ask_guard = access.guard("request_metric")

    @app.post("/api/v1/projects/{project_id}/metric-request", status_code=201)
    async def request_metric(request: Request, caller: Caller = Depends(ask_guard)) -> Response:  # noqa: B008
        async def action() -> tuple[int, dict[str, Any]]:
            project_id = model.object_id(request.path_params["project_id"], "project_id")
            new = await _new_request(definitions, project_id, await _json_body(request), caller)
            return 201, _answer(await tasks.open_request(new_request_id(), new))

        return await _audited(access, caller, "request_metric", None, action)

    refuse_guard = access.guard("refuse_metric_request")

    @app.post("/api/v1/metric-requests/{request_id}/refuse")
    async def refuse(request: Request, caller: Caller = Depends(refuse_guard)) -> Response:  # noqa: B008
        request_id = valid_request_id(request.path_params["request_id"])

        async def action() -> tuple[int, dict[str, Any]]:
            if request_id is None:
                raise _invalid()
            body = await _json_body(request)
            _strict(body, {"reason"}, set())
            reason = _reason(body["reason"])
            found = await tasks.request(request_id)
            if found is None or not is_recipient(found, caller):
                raise _not_found()
            if found.state != OFFEN:
                raise Conflict(request_id)
            name = line(caller.display_name) if caller.display_name else None
            closing = Closing(ABGELEHNT, caller.sub, name or None, reason=reason)
            return 200, _answer(await tasks.close_request(request_id, closing))

        return await _audited(access, caller, "refuse_metric_request", request_id, action)
