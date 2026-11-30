"""Source calls with the exchanged token of the acting person (d&a 1.5, F-D05).

Per call: the person (no service identity, DAT-14-A5), the catalog entry and
its declared reading tool (DAT-09), or, for the proof report only, its
declared writing tool (`write`, at most once, d&a 1.13), the arguments against the tool's declared
input schema, then the exchange for exactly the entry's audience and the call.
A chain from Studio is exchanged by the chain holder, a call of Data's own
interface by `papaia-data-ui` in one hop; Data holds no credential of a source
(DAT-06-A6, PLT-47-A5). Each call hands one `papaia.audit/1` row of the
calling side (`role: caller`) to the audit sink: the person (`sub`), the
client that presents the exchanged token (`azp`), the target audience, the
origin as the source records it, entry, tool as `operation` and the result;
never a token, never an argument, never content. The row is committed
before a result is handed back; a row that cannot be written fails the call
(DAT-25). The source writes the matching server row under the same
correlation id (PLT-47-A2, PLT-59-A4).

Before the exchange the call needs a place under the source's protection
(`papaia_data.sources.protection`, d&a 1.7): no lock, the limits per source
and per person kept. The call then runs with the source's time limit and ends
at once when the source is locked meanwhile. A result with more rows than the
source's row limit shows no number (`result_incomplete`). The audit row
carries the call's duration and row count (`detail`), never a value.

A tool of an SQL source (`GUARDED`) is called only with the shape of the
dataset version it reads, and only with arguments the query guard passed
(d&a 1.6, DAT-21): before any exchange, refused with 422 and the guard's code
otherwise. An error answer of such a tool is `DATA-SQL-ERROR`; its text is
never kept or passed on.

An embedded schema of the catalog is compiled on its own with an empty
registry: only references into the schema itself resolve, nothing is fetched
(kit contract exposes.md, "Embedded schemas").
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from papaia_kit.authz import AUDIT_FORMAT
from papaia_kit.errors import ErrorClass
from papaia_kit.exchange import ExchangedToken, ExchangeError
from referencing import Registry
from referencing.exceptions import Unresolvable

from papaia_data.audit import log_trail
from papaia_data.authz import WRITER, AuditSink, Caller
from papaia_data.identity import CHAIN_HOLDER, UI_CLIENT
from papaia_data.identity.exchange import ChainExchange, SelfExchange
from papaia_data.query.guard import (
    ERROR_CODE,
    GUARD_CODE,
    QueryRefused,
    Shape,
    check_run_arguments,
    check_table_arguments,
)
from papaia_data.sources.catalog import ENTRY_ID, TOOL, Source, SourceCatalog
from papaia_data.sources.errors import SourceError
from papaia_data.sources.mcp import McpTransport, ToolCallFailed, ToolResult
from papaia_data.sources.protection import Protection

log = logging.getLogger("papaia_data.sources")

WRITE_UNCLEAR: Final = "write_unclear"
# Failures of a call after which a write may or may not have happened.
_UNCLEAR: Final = frozenset({ErrorClass.UPSTREAM_UNAVAILABLE, ErrorClass.CONTRACT_MISMATCH})

# Tools of the SQL source and the guard check of their arguments.
GUARDED: Final[Mapping[str, Callable[[object, Shape], dict[str, Any]]]] = {
    "sql_run_select": check_run_arguments,
    "sql_query_table": check_table_arguments,
}


def _thaw(value: Any) -> Any:
    """A plain copy of a frozen catalog value, for the schema validator."""
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_thaw(item) for item in value]
    return value


class PersonTokens:
    """The exchanged token of the caller for one audience, by the way the caller came in."""

    def __init__(self, own: SelfExchange, chain: ChainExchange) -> None:
        self._own = own
        self._chain = chain

    def token_for(self, caller: Caller, audience: str) -> ExchangedToken:
        cid = caller.correlation_id
        if caller.session is not None:
            return self._own.exchange(caller.session, audience, correlation_id=cid)
        if caller.token is not None:
            return self._chain.exchange(
                caller.token, sub=caller.sub, audience=audience, correlation_id=cid
            )
        raise SourceError(ErrorClass.FORBIDDEN_OR_NOT_FOUND, "no_person", cid)


@dataclass(frozen=True)
class Reading:
    """The answer of one call and the catalog entry it came from, for the provenance."""

    source: Source
    tool: str
    result: ToolResult


class SourceGateway:
    """Runs one reading tool of a catalog source as the calling person."""

    def __init__(
        self,
        *,
        catalog: SourceCatalog,
        tokens: PersonTokens,
        transport: McpTransport,
        protection: Protection | None = None,
        audit: AuditSink | None = None,
        clock: Callable[[], float] = time.time,
        timer: Callable[[], float] = time.monotonic,
    ) -> None:
        self.catalog = catalog
        self.protection = protection or Protection()
        self._tokens = tokens
        self._transport = transport
        # The service passes the blocking sink of the outbox (`Outbox.sink`):
        # a call returns no result whose row is not committed. It waits for
        # the event loop, so `call` and `read` must run in a worker thread
        # (`run_in_threadpool` in an async route); on the event loop the sink
        # raises RuntimeError instead of blocking it.
        self._audit = audit or log_trail().sink
        self._clock = clock
        self._timer = timer

    def row_limit(self, entry_id: str) -> int:
        """Rows a result of `entry_id` may have; an adapter asks the source for one more."""
        return self.protection.setting(entry_id).limits.max_rows

    def now(self) -> datetime:
        """The gateway's clock as a moment, for the time of a reading."""
        return datetime.fromtimestamp(self._clock(), UTC)

    def call(
        self,
        caller: Caller,
        entry_id: object,
        name: object,
        arguments: object,
        *,
        shape: Shape | None = None,
    ) -> ToolResult:
        """Run tool `name` of catalog entry `entry_id`; `SourceError` when there is no result.

        `shape` is the dataset version an SQL tool reads; the query guard
        checks the arguments against it.
        """
        return self.read(caller, entry_id, name, arguments, shape=shape).result

    def read(
        self,
        caller: Caller,
        entry_id: object,
        name: object,
        arguments: object,
        *,
        shape: Shape | None = None,
    ) -> Reading:
        """As `call`, together with the catalog entry the answer came from."""
        return self._run(caller, entry_id, name, arguments, "read", shape=shape)

    def write(self, caller: Caller, entry_id: object, name: object, arguments: object) -> Reading:
        """Run the declared writing tool `name` once, as the calling person (d&a 1.13).

        Only a tool the entry declares with effect `write` and retry
        `at_most_once` is called, and never repeated. When the source may have
        written although no answer arrived (time out, failed or malformed
        answer), the refusal says `write_unclear`: the caller must not try
        again blindly.
        """
        return self._run(caller, entry_id, name, arguments, "write")

    def _run(
        self,
        caller: Caller,
        entry_id: object,
        name: object,
        arguments: object,
        effect: str,
        *,
        shape: Shape | None = None,
    ) -> Reading:
        cid = caller.correlation_id
        if not (
            isinstance(entry_id, str)
            and ENTRY_ID.fullmatch(entry_id)
            and isinstance(name, str)
            and TOOL.fullmatch(name)
        ):
            raise SourceError(ErrorClass.INVALID_INPUT, "malformed_name", cid)
        row = self._row(caller, entry_id, name, effect)
        started = self._timer()
        try:
            result = self._call(caller, entry_id, name, arguments, row=row, shape=shape)
        except SourceError as refused:
            row["detail"]["duration_ms"] = self._elapsed(started)
            row.update(result=refused.result, error_code=refused.code)
            self._audit(row)
            # The case behind the code, for the operator; no token, no argument.
            log.info(
                "source call refused: correlation_id=%s catalog_id=%s operation=%s reason=%s",
                cid,
                entry_id,
                name,
                refused.reason,
            )
            raise
        row["detail"]["duration_ms"] = self._elapsed(started)
        row["result"] = "allowed"
        self._audit(row)
        return result

    def _elapsed(self, started: float) -> int:
        return max(0, round((self._timer() - started) * 1000))

    def _call(
        self,
        caller: Caller,
        entry_id: str,
        name: str,
        arguments: object,
        *,
        row: dict[str, Any],
        shape: Shape | None,
    ) -> Reading:
        cid = caller.correlation_id
        if not caller.person:
            raise SourceError(ErrorClass.FORBIDDEN_OR_NOT_FOUND, "no_person", cid)
        source = self.catalog.source(entry_id, cid)
        row["aud"] = source.audience
        declared = source.operation(name)
        if declared is None:
            # The entry no longer describes this tool: nothing is shown (DAT-09-A5).
            raise SourceError(ErrorClass.CONTRACT_MISMATCH, "source_changed", cid)
        effect = row["effect"]
        if declared["effect"] != effect:
            raise SourceError(ErrorClass.FORBIDDEN_OR_NOT_FOUND, f"not_a_{effect}_operation", cid)
        if effect == "write" and declared.get("retry") != "at_most_once":
            raise SourceError(ErrorClass.CONTRACT_MISMATCH, "write_not_at_most_once", cid)
        guarded = _guard(name, arguments, shape, cid)
        if not isinstance(arguments, dict):
            raise SourceError(ErrorClass.INVALID_INPUT, "arguments_not_object", cid)
        try:
            schema = _thaw(declared["input_schema"])
            Draft202012Validator.check_schema(schema)
            # An empty registry of its own: a reference that does not point
            # into the schema is unresolvable and is never fetched.
            valid = Draft202012Validator(schema, registry=Registry()).is_valid(arguments)
        except (SchemaError, Unresolvable):
            raise SourceError(ErrorClass.CONTRACT_MISMATCH, "source_schema", cid) from None
        if not valid:
            raise SourceError(ErrorClass.INVALID_INPUT, "arguments_invalid", cid)
        with self.protection.admit(entry_id, caller.sub, cid) as permit:
            try:
                token = self._tokens.token_for(caller, source.audience)
            except ExchangeError as refused:
                raise SourceError(refused.error_class, refused.reason, cid) from None
            try:
                result = self._transport.call(
                    source.address,
                    name,
                    arguments,
                    token.headers(),
                    timeout=permit.limits.timeout_s,
                    abort=permit.abort,
                )
            except ToolCallFailed as failed:
                if effect == "write" and failed.error_class in _UNCLEAR:
                    # The request may have reached the source: it may have written.
                    log.info(
                        "source write unclear: correlation_id=%s reason=%s", cid, failed.reason
                    )
                    raise SourceError(failed.error_class, WRITE_UNCLEAR, cid) from None
                raise SourceError(failed.error_class, failed.reason, cid) from None
        if result.is_error:
            # The source decided with the person's rights: no access, no number.
            # The answer's text is never kept; an SQL source's has its own code.
            code = ERROR_CODE if guarded else None
            raise SourceError(ErrorClass.FORBIDDEN_OR_NOT_FOUND, "source_refused", cid, code=code)
        rows = _rows(result)
        row["detail"]["rows"] = rows
        if rows > permit.limits.max_rows:
            # More than the limit: no number is shown (d&a 1.7, DAT-04-A4).
            raise SourceError(ErrorClass.INVALID_INPUT, "result_incomplete", cid)
        return Reading(source, name, result)

    def _row(self, caller: Caller, entry_id: str, name: str, effect: str) -> dict[str, Any]:
        moment = self.now()
        azp, origin_azp, origin_source = _presenting(caller)
        return {
            "format": AUDIT_FORMAT,
            "time": moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z",
            "correlation_id": caller.correlation_id,
            "writer": WRITER,
            "event": "operation",
            "role": "caller",
            "sub": caller.sub,
            "identity_kind": "person" if caller.person else "service",
            "service_account": None if caller.person else caller.azp,
            "azp": azp,
            "aud": None,
            "origin_azp": origin_azp,
            "origin_source": origin_source,
            "catalog_id": entry_id,
            "operation": name,
            "effect": effect,
            "result": "error",
            "error_code": None,
            "detail": {},
        }


def _rows(result: ToolResult) -> int:
    """Rows of a result: the list `rows` of a structured answer, else the content items."""
    structured = result.structured
    if structured is not None and isinstance(structured.get("rows"), list):
        return len(structured["rows"])
    return len(result.content)


def _guard(name: str, arguments: object, shape: Shape | None, cid: str) -> bool:
    """The query guard for a tool of an SQL source; True when `name` is one."""
    check = GUARDED.get(name)
    if check is None:
        return False
    if shape is None:
        raise SourceError(ErrorClass.INVALID_INPUT, "guard_shape_missing", cid, code=GUARD_CODE)
    try:
        check(arguments, shape)
    except QueryRefused as refused:
        raise SourceError(
            ErrorClass.INVALID_INPUT, f"guard_{refused.rule}", cid, code=refused.code
        ) from None
    return True


def _presenting(caller: Caller) -> tuple[str, str | None, str | None]:
    """`azp`, `origin_azp` and `origin_source` as the source records the call.

    The source sees the exchanged token: its `azp` is the exchanging client.
    In a chain that is `papaia-data`, and the origin is the `azp` of the token
    Data received, enforced by the realm policy (`upstream_origins`, RE-03a).
    Data's own interface exchanges as `papaia-data-ui`, its own origin. A
    caller without a token of a person is refused before any exchange and
    names itself, without an origin.
    """
    if not caller.person:
        return caller.azp, None, None
    if caller.session is not None:
        return UI_CLIENT, UI_CLIENT, "azp"
    if caller.token is not None:
        return CHAIN_HOLDER, caller.azp, "policy"
    return caller.azp, None, None
