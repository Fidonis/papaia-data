"""Routes of the personal-area module API, version 2 (kit `contract/me-contract.md`).

- `GET  /api/v1/me`: the settings group `console` with its ETag
- `PUT  /api/v1/me/{group}`: replace a settings group (`If-Match`, `Idempotency-Key`)
- `GET  /api/v1/me/data/summary`: counts per category, never content
- `GET  /api/v1/me/data/export`: the person's own data (fresh sign-in)
- `POST /api/v1/me/data/projects/erase`: delete the person's projects with their
  question texts (fresh sign-in, `Idempotency-Key`, erasure journal first,
  receipt)

The person is the `sub` of the token, from nowhere else. A request that names
another person (`?sub=`) is refused with 403 `forbidden`; there is no way to
read or delete someone else's data here. Answers carry `Cache-Control:
no-store`; errors are `application/problem+json` with the contract code. Every
write hands one `papaia.audit/1` row with the correlation id to the audit sink
(allowed, or error with the contract code), never a value or a question.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit.authz import CORRELATION_HEADER

from papaia_data.authz import ME_CATALOG_ID, Access, AccessDenied, Caller, Guard
from papaia_data.me.declaration import (
    BASE,
    CATEGORY_TEXTS,
    DATA_CLASS,
    DECLARATION,
    ERASE_PROJECTS,
    EXPORT,
    GROUPS,
    MODULE,
    SUMMARY,
)
from papaia_data.me.journal import Journal, project_ref
from papaia_data.me.store import (
    Answer,
    Attempt,
    KeyInUse,
    KeyReused,
    MeStore,
    OwnDefinition,
    Project,
    Stale,
)

__all__ = ["FRESH_MAX_AGE", "MeProblem", "register"]

log = logging.getLogger("papaia_data.me")

CONTRACT: Final = 2
FRESH_MAX_AGE: Final = 300
MAX_BODY: Final = 64 * 1024
EXPORT_FORMAT: Final = "papaia-data.me-export/1"
PROBLEM: Final = "application/problem+json"
_NO_STORE: Final = {"Cache-Control": "no-store"}
_KEY = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_ETAG = re.compile(r'"([a-z][a-z0-9_]{0,63})-([0-9]{1,9})"')
_SUPPORTED_TYPES: Final = frozenset({"choice"})

# The validation below knows the field types Data declares; a new type needs it first.
if any(s["type"] not in _SUPPORTED_TYPES for g in GROUPS.values() for s in g["settings"]):
    raise RuntimeError("the declaration uses a field type the module API does not check")


class MeProblem(Exception):  # noqa: N818 - answered as application/problem+json
    def __init__(self, status: int, code: str, **extra: Any) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.extra = extra


class _JournalFailed(Exception):  # noqa: N818 - the deletion must not go ahead
    pass


class MeGuard(Guard):
    """The rights check of a Me route; a refusal in the contract's error form."""

    def __call__(self, request: Request) -> Caller:
        try:
            return super().__call__(request)
        except AccessDenied as denied:
            status = denied.envelope.status
            code = "unauthorized" if status == 401 else "forbidden"  # noqa: PLR2004 - HTTP status
            raise MeProblem(
                401 if code == "unauthorized" else 403,
                code,
                correlation_id=denied.envelope.correlation_id,
            ) from None


def _ok(caller: Caller, body: object, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        body,
        headers={**_NO_STORE, CORRELATION_HEADER: caller.correlation_id, **(headers or {})},
    )


def _problem_response(problem: MeProblem) -> JSONResponse:
    body = {"status": problem.status, "code": problem.code, **problem.extra}
    headers = dict(_NO_STORE)
    if problem.status == 401:  # noqa: PLR2004 - HTTP status
        headers["WWW-Authenticate"] = "Bearer"
    cid = problem.extra.get("correlation_id")
    if isinstance(cid, str):
        headers[CORRELATION_HEADER] = cid
    return JSONResponse(body, status_code=problem.status, headers=headers, media_type=PROBLEM)


def _etag(group: str, version: int) -> str:
    return f'"{group}-{version}"'


def _operation_id() -> str:
    return f"op-{secrets.token_hex(12)}"


def _receipt_id() -> str:
    return f"rcpt-{secrets.token_hex(12)}"


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- input -------------------------------------------------------------------------


async def _for_person(request: Request, caller: Caller, access: Access, operation: str) -> None:
    """Refuse a request that names another person; only `sub` may be named, once."""
    names = [name for name, _ in request.query_params.multi_items()]
    if any(name != "sub" for name in names) or len(names) > 1:
        raise MeProblem(400, "malformed_request", correlation_id=caller.correlation_id)
    named = request.query_params.get("sub")
    if named is not None and named != caller.sub:
        await access.deny(caller, operation, "forbidden", ME_CATALOG_ID)
        raise MeProblem(403, "forbidden", correlation_id=caller.correlation_id)


def _fresh(caller: Caller, access: Access) -> None:
    signed_in = caller.auth_time
    if signed_in is None or access.now() - signed_in > FRESH_MAX_AGE:
        raise MeProblem(
            403, "step_up_required", max_age=FRESH_MAX_AGE, correlation_id=caller.correlation_id
        )


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("duplicate key")
    return found


def _reject_constant(name: str) -> object:
    raise ValueError(f"constant {name} is not JSON")


async def _body(request: Request, caller: Caller) -> tuple[dict[str, Any], str]:
    """The JSON object of the request and the SHA-256 of its canonical form."""
    malformed = MeProblem(400, "malformed_request", correlation_id=caller.correlation_id)
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media != "application/json":
        raise malformed
    received = bytearray()
    async for chunk in request.stream():
        received += chunk
        if len(received) > MAX_BODY:
            raise malformed
    try:
        body = json.loads(
            bytes(received), object_pairs_hook=_unique, parse_constant=_reject_constant
        )
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise malformed from None
    if not isinstance(body, dict):
        raise malformed
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return body, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _idempotency_key(request: Request, caller: Caller) -> str:
    raw = request.headers.get("idempotency-key", "").strip()
    if len(raw) > 2 and raw.startswith('"') and raw.endswith('"'):  # noqa: PLR2004
        raw = raw[1:-1]
    key = raw.lower()
    if not _KEY.fullmatch(key):
        raise MeProblem(400, "malformed_request", correlation_id=caller.correlation_id)
    return key


def _version_of(if_match: str, group: str) -> int | None:
    """The version an `If-Match` of this group names; None for anything else."""
    match = _ETAG.fullmatch(if_match.strip())
    if match is None or match.group(1) != group:
        return None
    return int(match.group(2))


def _field_errors(group: dict[str, Any], body: dict[str, Any]) -> list[dict[str, str]]:
    specs = {s["key"]: s for s in group["settings"]}
    errors: list[dict[str, str]] = []
    for key in body:
        spec = specs.get(key)
        if spec is None:
            errors.append({"pointer": f"/{key}", "code": "unknown_key"})
        elif spec.get("editable", True) is False:
            errors.append({"pointer": f"/{key}", "code": "read_only"})
    for key, spec in specs.items():
        if spec.get("editable", True) is False:
            continue
        if key not in body:
            errors.append({"pointer": f"/{key}", "code": "required"})
            continue
        value = body[key]
        options = [o["value"] for o in spec["options"]]
        if not any(type(value) is type(option) for option in options):
            errors.append({"pointer": f"/{key}", "code": "wrong_type"})
        elif value not in options:
            errors.append({"pointer": f"/{key}", "code": "not_an_option"})
    # Pointers are built from keys of the body; keep them within the schema's bound.
    return [e for e in errors if len(e["pointer"]) <= 200][:64]  # noqa: PLR2004


def _values(group: dict[str, Any], stored: dict[str, Any]) -> dict[str, Any]:
    """Every declared key: the stored value, else the default."""
    return {
        s["key"]: stored.get(s["key"], s.get("default"))
        for s in group["settings"]
        if s["key"] in stored or "default" in s
    }


# --- routes --------------------------------------------------------------------------


def _project(p: Project) -> dict[str, Any]:
    return {
        "id": p.id,
        "title": p.title,
        "step": p.step,
        "state": p.state,
        "question_text": p.question_text,
        "created_at": _timestamp(p.created_at),
        "updated_at": _timestamp(p.updated_at),
    }


def _definition(d: OwnDefinition) -> dict[str, Any]:
    return {
        "kind": d.kind,
        "id": d.id,
        "latest_version": d.latest_version,
        "status": d.status,
        "data_class": d.data_class,
        "created_at": _timestamp(d.created_at),
        "used": d.used,
        "content": d.content,
    }


class _Handlers:
    """What the routes do, after the rights check."""

    def __init__(self, me: MeStore, access: Access, journal: Journal | None) -> None:
        self.me = me
        self.access = access
        self.journal = journal

    async def _remembered(self, attempt: Attempt, caller: Caller) -> Answer | None:
        try:
            return await self.me.remembered(attempt)
        except KeyReused:
            raise MeProblem(409, "conflict", correlation_id=caller.correlation_id) from None

    async def _values_of(self, sub: str) -> dict[str, tuple[int, dict[str, Any]]]:
        found = {}
        for group_id, group in GROUPS.items():
            state = await self.me.group(sub, group_id)
            found[group_id] = (state.version, _values(group, state.values))
        return found

    async def read(self, request: Request, caller: Caller) -> Response:
        await _for_person(request, caller, self.access, "me_read")
        groups = {
            group_id: {"etag": _etag(group_id, version), "values": values}
            for group_id, (version, values) in (await self._values_of(caller.sub)).items()
        }
        return _ok(caller, {"contract": CONTRACT, "module": MODULE, "groups": groups})

    async def replace(self, request: Request, caller: Caller) -> Response:
        operation = "me_replace_settings"
        await _for_person(request, caller, self.access, operation)
        group_id = request.path_params["group"]
        group = GROUPS.get(group_id)
        ref = {"type": "me_settings", "id": group_id if group else "unknown"}
        cid = caller.correlation_id
        try:
            if group is None:
                raise MeProblem(404, "unknown_group", correlation_id=cid)
            body, fingerprint = await _body(request, caller)
            if_match = request.headers.get("if-match")
            if if_match is None:
                raise MeProblem(428, "precondition_required", correlation_id=cid)
            key = _idempotency_key(request, caller)
            attempt = Attempt(caller.sub, "PUT", request.url.path, key, fingerprint)
            first = await self._remembered(attempt, caller)
            if first is None:
                first = await _replace(
                    self.me, attempt, group, body, if_match=if_match, caller=caller
                )
                await self.access.record(
                    caller,
                    operation,
                    result="allowed",
                    object_ref=ref,
                    data_class=DATA_CLASS,
                    catalog_id=ME_CATALOG_ID,
                )
        except MeProblem as refused:
            await self.access.record(
                caller,
                operation,
                result="error",
                object_ref=ref,
                error_code=refused.code,
                catalog_id=ME_CATALOG_ID,
            )
            raise
        return _ok(caller, first.body, {"ETag": first.body["etag"]})

    async def summary(self, request: Request, caller: Caller) -> Response:
        await _for_person(request, caller, self.access, "me_read_summary")
        counts = await self.me.counts(caller.sub)
        numbers = {
            "projects": counts.projects,
            "definitions": counts.definitions,
            "used_definitions": counts.used_definitions,
        }
        categories = [
            {
                "id": c["id"],
                **CATEGORY_TEXTS[c["id"]],
                "count": numbers[c["id"]],
                "data_class": DATA_CLASS,
            }
            for c in DECLARATION["data"]["categories"]
        ]
        return _ok(caller, {"contract": CONTRACT, "categories": categories})

    async def export(self, request: Request, caller: Caller) -> Response:
        await _for_person(request, caller, self.access, "me_export")
        _fresh(caller, self.access)
        settings = {
            group_id: values
            for group_id, (_, values) in (await self._values_of(caller.sub)).items()
        }
        return _ok(
            caller,
            {
                "format": EXPORT_FORMAT,
                "module": MODULE,
                "exported_at": _timestamp(datetime.fromtimestamp(self.access.now(), UTC)),
                "settings": settings,
                "projects": [_project(p) for p in await self.me.projects(caller.sub)],
                "definitions": [_definition(d) for d in await self.me.own_definitions(caller.sub)],
            },
        )

    async def erase(self, request: Request, caller: Caller) -> Response:
        operation = "me_erase_projects"
        await _for_person(request, caller, self.access, operation)
        ref = {"type": "me_category", "id": "projects"}
        cid = caller.correlation_id
        try:
            _fresh(caller, self.access)
            body, fingerprint = await _body(request, caller)
            if body:
                # Projects are deleted by the person (mode self): the body is empty.
                raise MeProblem(400, "malformed_request", correlation_id=cid)
            key = _idempotency_key(request, caller)
            attempt = Attempt(caller.sub, "POST", request.url.path, key, fingerprint)
            first = await self._remembered(attempt, caller)
            if first is None:
                first = await _erase(self.me, attempt, self.journal, caller)
                await self.access.record(
                    caller,
                    operation,
                    result="allowed",
                    object_ref=ref,
                    data_class=DATA_CLASS,
                    detail={"count": int(first.body["deleted"])},
                    catalog_id=ME_CATALOG_ID,
                )
        except MeProblem as refused:
            await self.access.record(
                caller,
                operation,
                result="error",
                object_ref=ref,
                error_code=refused.code,
                catalog_id=ME_CATALOG_ID,
            )
            raise
        return _ok(caller, first.body)


def register(app: FastAPI, me: MeStore, access: Access, journal: Journal | None) -> None:
    """Add the routes of the module API to the application."""
    handlers = _Handlers(me, access, journal)

    @app.exception_handler(MeProblem)
    async def problem(_: Request, exc: MeProblem) -> Response:
        return _problem_response(exc)

    def guard(operation: str) -> MeGuard:
        plain = access.guard(operation, ME_CATALOG_ID)
        return MeGuard(plain.access, plain.rule)

    @app.get(BASE)
    async def read(request: Request, caller: Caller = Depends(guard("me_read"))) -> Response:  # noqa: B008
        return await handlers.read(request, caller)

    @app.put(f"{BASE}/{{group}}")
    async def replace(
        request: Request,
        caller: Caller = Depends(guard("me_replace_settings")),  # noqa: B008
    ) -> Response:
        return await handlers.replace(request, caller)

    @app.get(SUMMARY)
    async def summary(
        request: Request,
        caller: Caller = Depends(guard("me_read_summary")),  # noqa: B008
    ) -> Response:
        return await handlers.summary(request, caller)

    @app.get(EXPORT)
    async def export(request: Request, caller: Caller = Depends(guard("me_export"))) -> Response:  # noqa: B008
        return await handlers.export(request, caller)

    @app.post(ERASE_PROJECTS)
    async def erase(
        request: Request,
        caller: Caller = Depends(guard("me_erase_projects")),  # noqa: B008
    ) -> Response:
        return await handlers.erase(request, caller)


async def _replace(
    me: MeStore,
    attempt: Attempt,
    group: dict[str, Any],
    body: dict[str, Any],
    *,
    if_match: str,
    caller: Caller,
) -> Answer:
    cid = caller.correlation_id
    group_id = group["id"]
    errors = _field_errors(group, body)
    if errors:
        raise MeProblem(422, "invalid", errors=errors, correlation_id=cid)
    base = _version_of(if_match, group_id)
    current = await me.group(attempt.sub, group_id)
    if base != current.version:
        raise MeProblem(412, "stale", etag=_etag(group_id, current.version), correlation_id=cid)
    values = {k: v for k, v in body.items()}
    operation_id = _operation_id()

    def answer(version: int) -> Answer:
        return Answer(
            200,
            {
                "etag": _etag(group_id, version),
                "values": _values(group, values),
                "operation_id": operation_id,
            },
        )

    try:
        return await me.replace_group(attempt, group_id, current.version, values, answer)
    except Stale as stale:
        raise MeProblem(
            412, "stale", etag=_etag(group_id, stale.version), correlation_id=cid
        ) from None
    except KeyInUse:
        return await _repeat(me, attempt, caller)


async def _erase(me: MeStore, attempt: Attempt, journal: Journal | None, caller: Caller) -> Answer:
    operation_id, receipt_id = _operation_id(), _receipt_id()

    async def write_journal(ids: Sequence[str]) -> int | None:
        if journal is None:
            return None
        seq: int | None = None
        try:
            for project_id in ids:
                seq = await asyncio.to_thread(
                    journal.record_erase,
                    project_ref(project_id),
                    attempt.sub,
                    caller.correlation_id,
                )
        except Exception as failed:
            # The type only: the kit names places, never content, but stay on the safe side.
            log.error("erasure journal not written: %s", type(failed).__name__)
            raise _JournalFailed from None
        return seq

    def answer(deleted: int) -> Answer:
        return Answer(
            200,
            {
                "receipt_id": receipt_id,
                "operation_id": operation_id,
                "mode": "self",
                "state": "done",
                "deleted": deleted,
            },
        )

    try:
        return await me.erase_projects(attempt, write_journal, answer)
    except _JournalFailed:
        # Nothing was deleted; the person tries again later.
        raise MeProblem(503, "maintenance", correlation_id=caller.correlation_id) from None
    except KeyInUse:
        return await _repeat(me, attempt, caller)


async def _repeat(me: MeStore, attempt: Attempt, caller: Caller) -> Answer:
    """A concurrent request with the same key finished first: its answer, or a conflict."""
    try:
        first = await me.remembered(attempt)
    except KeyReused:
        first = None
    if first is None:
        raise MeProblem(409, "conflict", correlation_id=caller.correlation_id)
    return first
