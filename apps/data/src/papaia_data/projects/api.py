"""`/api/v1/projects`: the person's own projects (DAT-01; d&a 1.10, 1.20).

- `GET /api/v1/projects`: the caller's projects, most recently changed first.
- `POST /api/v1/projects` (body `{title?, question?}`): a new project; with a
  question it starts at `question`, without one at `dataset`. The proposal
  for the question is `POST /api/v1/suggest`; nothing is asked here.
- `GET /api/v1/projects/{id}`: one of the caller's projects.
- `PATCH /api/v1/projects/{id}` (body with at least one of `title`,
  `selection` `{dataset, metric?, dimension?}` by id, `step`): the same rules
  as the pages; a step beyond what the selection allows is refused.

Unknown fields, unknown ids and a dimension the metric does not allow answer
422 `PK-INPUT-001`; a project of someone else answers the same 404 as one that
does not exist. Every write leaves one audit row with the project id.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import Response

from papaia_data.authz import Caller
from papaia_data.definitions.api import _json_body, _refusal, _Refused, _reply
from papaia_data.me.store import Project
from papaia_data.projects.dialog import Dialog, body_of, reached

if TYPE_CHECKING:
    from papaia_data.app import Services

__all__ = ["project_dict", "register"]

log = logging.getLogger("papaia_data.projects")

_INPUT: Final = "PK-INPUT-001"
_INTERNAL: Final = "PK-INTERNAL-001"


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def project_dict(project: Project) -> dict[str, Any]:
    analysis = None
    if project.analysis_id is not None:
        analysis = {"id": project.analysis_id, "version": project.analysis_version}
    return {
        "id": project.id,
        "title": project.title,
        "step": reached(project),
        "state": project.state,
        "question": project.question_text,
        "selection": dict(project.selection),
        "analysis": analysis,
        "created_at": _iso(project.created_at),
        "updated_at": _iso(project.updated_at),
    }


async def _answered(
    services: Services,
    caller: Caller,
    operation: str,
    action: Callable[[], Awaitable[tuple[int, Project]]],
    *,
    write: bool,
) -> Response:
    """Run a route; a refused write leaves its own audit row (a write that went through has one)."""
    try:
        status, project = await action()
    except _Refused as raised:
        refused = raised
    except Exception as failed:  # noqa: BLE001 - never a stack trace or a value to the caller
        log.error("project %s failed: %s", operation, type(failed).__name__)
        refused = _Refused(_INTERNAL, 500)
    else:
        return _reply(caller, project_dict(project), status)
    if write:
        result = "denied" if refused.status == 403 else "error"  # noqa: PLR2004
        await services.access.record(caller, operation, result=result, error_code=refused.code)
    return _refusal(caller, refused)


def register(routes: FastAPI, services: Services) -> None:
    """Add the four routes of the projects to the application."""
    dialog = Dialog(services)
    access = services.access
    item = "/api/v1/projects/{project_id}"
    guards = {
        operation: access.guard(operation)
        for operation in ("list_projects", "create_project", "read_project", "update_project")
    }

    @routes.get("/api/v1/projects")
    async def mine(request: Request, caller: Caller = Depends(guards["list_projects"])) -> Response:  # noqa: B008
        if request.url.query:
            return _refusal(caller, _Refused(_INPUT, 422))
        found = await services.projects.mine(caller.sub)
        return _reply(caller, {"projects": [project_dict(p) for p in found]})

    @routes.post("/api/v1/projects", status_code=201)
    async def create(
        request: Request,
        caller: Caller = Depends(guards["create_project"]),  # noqa: B008
    ) -> Response:
        async def action() -> tuple[int, Project]:
            question, title = body_of(await _json_body(request))
            return 201, await dialog.start(caller, "create_project", question=question, title=title)

        return await _answered(services, caller, "create_project", action, write=True)

    @routes.get(item)
    async def read(request: Request, caller: Caller = Depends(guards["read_project"])) -> Response:  # noqa: B008
        async def action() -> tuple[int, Project]:
            if request.url.query:
                raise _Refused(_INPUT, 422)
            return 200, await dialog.own(caller, request.path_params["project_id"])

        return await _answered(services, caller, "read_project", action, write=False)

    @routes.patch(item)
    async def update(
        request: Request,
        caller: Caller = Depends(guards["update_project"]),  # noqa: B008
    ) -> Response:
        async def action() -> tuple[int, Project]:
            project = await dialog.own(caller, request.path_params["project_id"])
            body = await _json_body(request)
            return 200, await dialog.patch(caller, "update_project", project, body)

        return await _answered(services, caller, "update_project", action, write=True)
