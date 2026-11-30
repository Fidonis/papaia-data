"""Routes of the handover to Studio (DAT-17, DAT-18; d&a 1.11, 1.20).

- `POST /api/v1/analyses/{id}/handover` (body `{"version": n}`): builds the
  handover object of that analysis version, exchanges the session token of
  Data's own interface for the audience `papaia-studio` (one hop, RE-59),
  sends the object to Studio's gateway and keeps Studio's answer at the
  analysis. `201` with the draft address the browser goes to; `200` with the
  first answer when the version was handed over before (one idempotency key per
  analysis version, STU-15-A5).
- `GET /api/v1/analyses/{id}/handover`: whether the handover is offered (Studio
  in the catalog, DAT-18-A5) and every handover of the analysis with its draft
  or Studio's refusal: the way back shows the draft at the analysis (DAT-18-A4).

Only the person who made the analysis hands it over or sees its handovers;
anyone else gets the same 404 as for an analysis that does not exist. Only a
session of Data's own interface hands over: a received token is never
exchanged for Studio. A refusal of Studio is named and changes nothing at the
analysis: unknown contract version 409 `PK-CONTRACT-001` (DAT-17-A4), no right
403 `PK-ACCESS-001` (DAT-18-A6), Studio not offered or not reachable 503
`PK-UPSTREAM-001`. Without build right in Studio (d&a 1.10 step 5, RE-77) the
handover is refused with 403 `DATA-BUILD-RIGHT` before anything is opened or
sent; Studio's own `403 STUDIO-BUILD-001` is answered the same way. Every
attempt leaves one `papaia.audit/1` row with effect `send`; neither the token
nor the draft address is ever part of it. Data has no function to build,
arrange or store dashboards (DAT-18-A7).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.errors import CONTENT_TYPE, ErrorClass, build_envelope
from papaia_kit.exchange import ExchangeError
from starlette.concurrency import run_in_threadpool

from papaia_data.authz import Caller
from papaia_data.definitions import model
from papaia_data.definitions.api import (
    BUILD_RIGHT,
    _json_body,
    _path_id,
    _refusal,
    _Refused,
    _reply,
)
from papaia_data.definitions.model import InvalidDefinition, Version
from papaia_data.definitions.store import Handover
from papaia_data.handover.contract import NotHandedOver
from papaia_data.handover.studio import AUDIENCE, BUILD_RIGHT_CODE, Accepted, Refused, Requested
from papaia_data.identity import SESSION_COOKIE, UI_CLIENT

if TYPE_CHECKING:
    from papaia_data.app import Services

__all__ = [
    "BUILD_REQUEST",
    "Failure",
    "hand_over_version",
    "register",
    "request_build_right",
    "studio_token",
]

log = logging.getLogger("papaia_data.handover")

OPERATION: Final = "hand_over_analysis"
# "Baurecht anfragen" from the handover step (d&a 1.10 step 5, RE-77).
BUILD_REQUEST: Final = "request_build_right"
_NO_STORE: Final = {"Cache-Control": "no-store"}
_INPUT: Final = "PK-INPUT-001"
_ACCESS: Final = "PK-ACCESS-001"
_UPSTREAM: Final = "PK-UPSTREAM-001"
_CONTRACT: Final = "PK-CONTRACT-001"
_INTERNAL: Final = "PK-INTERNAL-001"
# Names the contract in a 409 (the envelope's code form of `papaia.data-handover/1`).
_CONTRACT_CODE: Final = "data-handover-1"


class _ContractRefused(Exception):  # noqa: N818 - Studio refused the contract version
    """Answered as 409 `PK-CONTRACT-001` naming the contract."""


def _answer(caller: Caller, handover: Handover, status: int) -> JSONResponse:
    body: dict[str, Any] = {
        "analysis": {"id": handover.analysis_id, "version": handover.analysis_version},
        **handover.to_dict(),
    }
    del body["analysis_version"]
    return _reply(caller, body, status)


def _contract_refusal(caller: Caller) -> JSONResponse:
    envelope = build_envelope(
        _CONTRACT, correlation_id=caller.correlation_id, status=409, contract_code=_CONTRACT_CODE
    )
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def _version_of(body: dict[str, Any]) -> int:
    if set(body) != {"version"}:
        raise _Refused(_INPUT, 422)
    try:
        return model.version_number(body["version"])
    except InvalidDefinition:
        raise _Refused(_INPUT, 422) from None


class Desk:
    """The rules of the handover, independent of the routes."""

    def __init__(self, services: Services) -> None:
        self.services = services
        self.store = services.store
        self.studio = services.studio

    async def owned(self, analysis_id: str, version: int, caller: Caller) -> Version:
        found = await self.store.version("analysis", analysis_id, version)
        if found is None or found.responsible_sub != caller.sub:
            raise _Refused(_ACCESS, 404)
        return found

    async def build(self, analysis: Version, caller: Caller) -> Handover:
        metrics = []
        for ref in model.metric_refs(analysis.content):
            metric = await self.store.version("metric", ref.id, ref.version)
            if metric is None:
                raise _Refused(_INTERNAL, 500)
            metrics.append(metric)
        key = str(uuid.uuid4())
        try:
            document = self.services.contract.build(
                analysis, metrics, key=key, public_url=self.services.public_url
            )
        except NotHandedOver:
            raise _Refused(_INPUT, 422) from None
        return Handover(analysis.id, analysis.version, key, caller.sub, document)

    async def send(
        self, request: Request, caller: Caller, analysis_id: str, seen: dict[str, Any]
    ) -> tuple[int, Handover]:
        session = self.services.sign_in.sessions.get(request.cookies.get(SESSION_COOKIE))
        # The rights check let the caller through; the exchange for Studio
        # takes only the own session token of Data's interface (RE-59).
        if caller.azp != UI_CLIENT or session is None or session.sub != caller.sub:
            raise _Refused(_ACCESS, 403)
        version = _version_of(await _json_body(request))
        return await self.send_version(request, caller, (analysis_id, version), seen)

    async def send_version(
        self,
        request: Request,
        caller: Caller,
        target: tuple[str, int],
        seen: dict[str, Any],
    ) -> tuple[int, Handover]:
        """Hand over one analysis version of the caller with the session of the request."""
        session = self.services.sign_in.sessions.get(request.cookies.get(SESSION_COOKIE))
        if caller.azp != UI_CLIENT or session is None or session.sub != caller.sub:
            raise _Refused(_ACCESS, 403)
        analysis_id, version = target
        analysis = await self.owned(analysis_id, version, caller)
        seen.update(version=version, data_class=analysis.data_class)
        url = self.studio.handover_url()
        if url is None:
            raise _Refused(_UPSTREAM, 503)
        handover = await self.store.handover(analysis_id, version)
        if handover is not None and handover.state == "accepted":
            return 200, handover
        if not self.studio.may_build(caller.roles):
            # The pre-check: nothing is opened, exchanged or sent.
            raise _Refused(BUILD_RIGHT, 403)
        if handover is None:
            handover = await self.store.open_handover(await self.build(analysis, caller))
        token = await studio_token(self.services, request, caller)
        outcome = await run_in_threadpool(
            self.studio.send, url, token, handover.document, caller.correlation_id
        )
        return await self.settle(handover, outcome)

    async def settle(self, handover: Handover, outcome: Accepted | Refused) -> tuple[int, Handover]:
        ids = (handover.analysis_id, handover.analysis_version)
        if isinstance(outcome, Accepted):
            accepted = await self.store.settle_handover(
                *ids,
                "accepted",
                draft_id=outcome.draft_id,
                draft_url=outcome.draft_url,
                studio_code=None,
            )
            return 201, accepted
        if outcome.kind == "unavailable":
            # Nothing was made in Studio; the handover can be sent again.
            raise _Refused(_UPSTREAM, 503)
        await self.store.settle_handover(
            *ids, "refused", draft_id=None, draft_url=None, studio_code=outcome.studio_code
        )
        if outcome.kind == "contract":
            raise _ContractRefused
        if outcome.studio_code == BUILD_RIGHT_CODE:
            raise _Refused(BUILD_RIGHT, 403)
        raise _Refused(_ACCESS, 403)

    async def listing(self, request: Request, caller: Caller) -> dict[str, Any]:
        if request.url.query:
            raise _Refused(_INPUT, 422)
        analysis_id = _path_id(request.path_params["analysis_id"])
        history = await self.store.history("analysis", analysis_id)
        if not history or history[0].responsible_sub != caller.sub:
            raise _Refused(_ACCESS, 404)
        found = await self.store.handovers(analysis_id)
        return {
            "analysis": analysis_id,
            "offered": self.studio.handover_url() is not None,
            "handovers": [h.to_dict() for h in found],
        }


async def studio_token(services: Services, request: Request, caller: Caller) -> str:
    """The session token of Data's own interface exchanged for Studio (one hop, RE-59).

    Only the caller's own session of `papaia-data-ui` is exchanged, never a
    received token: anything else is 403 `PK-ACCESS-001`.
    """
    session = services.sign_in.sessions.get(request.cookies.get(SESSION_COOKIE))
    if caller.azp != UI_CLIENT or session is None or session.sub != caller.sub:
        raise _Refused(_ACCESS, 403)
    try:
        token = await run_in_threadpool(
            services.exchange.exchange, session, AUDIENCE, correlation_id=caller.correlation_id
        )
    except ExchangeError as refused:
        if refused.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND:
            raise _Refused(_ACCESS, 403) from None
        raise _Refused(_UPSTREAM, 503) from None
    return str(token.access_token)


def register(routes: FastAPI, services: Services) -> None:
    """Add the two routes of the handover to the application."""
    desk = Desk(services)
    send_guard = services.access.guard(OPERATION)
    read_guard = services.access.guard("read_analysis_handover")
    path = "/api/v1/analyses/{analysis_id}/handover"

    @routes.post(path)
    async def hand_over(request: Request, caller: Caller = Depends(send_guard)) -> Response:  # noqa: B008
        try:
            analysis_id: str | None = model.object_id(request.path_params["analysis_id"])
        except InvalidDefinition:
            analysis_id = None
        seen: dict[str, Any] = {}
        return await _audited(
            services,
            caller,
            (analysis_id, seen),
            lambda: desk.send(request, caller, analysis_id or "", seen),
        )

    @routes.get(path)
    async def read(request: Request, caller: Caller = Depends(read_guard)) -> Response:  # noqa: B008
        try:
            listing = await desk.listing(request, caller)
        except _Refused as refused:
            return _refusal(caller, refused)
        return _reply(caller, listing)


@dataclass(frozen=True)
class Failure:
    """A handover that did not go through: the code and status of the answer."""

    code: str
    status: int


async def hand_over_version(
    services: Services, request: Request, caller: Caller, analysis_id: str, version: int
) -> tuple[int, Handover] | Failure:
    """Hand over an analysis version from a page of Data; audited as the route is."""
    desk = Desk(services)
    seen: dict[str, Any] = {"version": version}
    return await _attempt(
        services,
        caller,
        (analysis_id, seen),
        lambda: desk.send_version(request, caller, (analysis_id, version), seen),
    )


async def _audited(
    services: Services,
    caller: Caller,
    subject: tuple[str | None, dict[str, Any]],
    action: Callable[[], Awaitable[tuple[int, Handover]]],
) -> Response:
    outcome = await _attempt(services, caller, subject, action)
    if isinstance(outcome, Failure):
        if outcome.code == _CONTRACT:
            return _contract_refusal(caller)
        return _refusal(caller, _Refused(outcome.code, outcome.status))
    status, handover = outcome
    return _answer(caller, handover, status)


async def _attempt(
    services: Services,
    caller: Caller,
    subject: tuple[str | None, dict[str, Any]],
    action: Callable[[], Awaitable[tuple[int, Handover]]],
) -> tuple[int, Handover] | Failure:
    """Run the handover and hand one audit row to the sink, whatever the outcome.

    `subject` is the analysis id and what the action learnt of it so far
    (version and data class), so a refusal names the version too.
    """
    analysis_id, seen = subject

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
        )

    try:
        if analysis_id is None:
            raise _Refused(_INPUT, 422)
        status, handover = await action()
    except _Refused as refused:
        await audit("error", refused.code)
        return Failure(refused.code, refused.status)
    except _ContractRefused:
        await audit("error", _CONTRACT)
        return Failure(_CONTRACT, 409)
    except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
        # The type only: a message can quote stored values or an address.
        log.error("handover failed: %s", type(failed).__name__)
        await audit("error", _INTERNAL)
        return Failure(_INTERNAL, 500)
    await audit("allowed", None)
    return status, handover


async def request_build_right(
    services: Services, request: Request, caller: Caller, project_id: str
) -> Requested | Failure:
    """Ask Studio for the caller's build right: one request, one audit row (RE-77).

    The request goes to the address Studio declares, with the caller's own
    session token exchanged for `papaia-studio`; the body names no one, so
    Studio files it for the token's person only. Neither the token nor
    Studio's answer reaches the row; the project is named by its id.
    """

    async def audit(result: str, code: str | None) -> None:
        await services.access.record(
            caller,
            BUILD_REQUEST,
            result=result,
            object_ref={"type": "project", "id": project_id},
            error_code=code,
        )

    try:
        url = services.studio.build_requests_url()
        if url is None:
            raise _Refused(_UPSTREAM, 503)
        token = await studio_token(services, request, caller)
        outcome = await run_in_threadpool(
            services.studio.request_build, url, token, caller.correlation_id
        )
        if isinstance(outcome, Refused):
            raise _Refused(_ACCESS, 403) if outcome.kind == "right" else _Refused(_UPSTREAM, 503)
    except _Refused as refused:
        await audit("error", refused.code)
        return Failure(refused.code, refused.status)
    except Exception as failed:  # noqa: BLE001 - every attempt leaves an audit row
        log.error("build request failed: %s", type(failed).__name__)
        await audit("error", _INTERNAL)
        return Failure(_INTERNAL, 500)
    await audit("allowed", None)
    return outcome
