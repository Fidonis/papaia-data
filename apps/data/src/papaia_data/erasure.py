"""Data's erasure journal after a restore: replay and start check (sicherheit §4.9; BE-16, BE-16a).

The deletions of the personal area write the journal before they commit
(`papaia_data.me.journal`). A database brought back from a backup is older
than the journal; this module brings it level again and keeps the service
closed until then (PLT-66, RE-65):

- `replay` is the module action `erasure-replay` of `papaia-ctl restore`,
  `rollback` and `recover-snapshot` (`python -m papaia_data erasure-replay`,
  contract generation 14). It runs before the service starts and applies every
  journal line after the database's applied seq again. Data never replays on
  its own. An installation that keeps no journal at the backup target says so
  with `PAPAIA_ERASURE_TARGET=none` (core 1.14.0); then the lines of the local
  copy are applied, and the row on standard output says what that copy was
  worth (`detail.source: local_copy`, `detail.local_copy: complete`, `behind`
  or `missing`). All three end with 0, and the core warns the operator about
  the last two.
- `check` is the kit's start check (`papaia_kit.erasure.StartGate`): behind
  the journal, or with an applied seq that cannot be read, the service is not
  ready, `/healthz` says `down` and every request except the probes gets 503
  `PK-UPSTREAM-001` (`StartGateMiddleware`). A provisional result (target not
  reachable, mirror or local copy level) is checked again every 15 minutes.
- `handle_lifecycle` serves the core start gate's `POST /internal/lifecycle`
  (`erasure-replay`, `post-restore`) through the kit's `LifecycleHandler`;
  the mTLS listener that names the caller is `papaia_data.lifecycle`.

Data journals one kind of line only: `erase` of `project:<id>`, a project of
the guided dialog with its question about a metric. Definitions (datasets,
metrics, analyses) are never deleted, so no line names one. A line of another
kind or object stops the replay instead of being skipped: a journal Data did
not write is not applied. Every replay, refusal and change of the start state
writes one `papaia.audit/1` row with counts only, never a reference or text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal, Protocol

from papaia_kit.correlation import CORRELATION_HEADER, accept_correlation_id
from papaia_kit.erasure import (
    AuditSink,
    ErasureJournal,
    JournalEntry,
    JournalUnavailableError,
    Kind,
    LifecycleHandler,
    LifecycleResponse,
    ModuleNotReadyError,
    ReplayTrigger,
    StartGate,
    StateEpochCheck,
    erasure_replayed_event,
    read_journal,
    replay,
    replay_detail,
)
from papaia_kit.erasure._audit import audit_submission, failure_code
from papaia_kit.erasure._entry import format_at
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from papaia_data.authz import WRITER
from papaia_data.me.journal import JOURNAL_MODULE, project_ref

__all__ = [
    "DEFAULT_CALLERS",
    "EXEMPT_PATHS",
    "NO_TARGET",
    "ErasureState",
    "ForeignEntryError",
    "ReplayStore",
    "StartGateMiddleware",
    "project_of",
]

log = logging.getLogger("papaia_data.erasure")

# The core's lifecycle service; DATA_LIFECYCLE_CALLERS may name more.
DEFAULT_CALLERS: Final = ("papaia-lifecycle",)
# The probes report the state; everything else waits for the journal.
EXEMPT_PATHS: Final = frozenset({"/healthz", "/readyz"})
# The triggers of the command; `lifecycle` belongs to POST /internal/lifecycle.
_COMMAND_TRIGGERS: Final = frozenset(
    {ReplayTrigger.RESTORE, ReplayTrigger.ROLLBACK, ReplayTrigger.RECOVER_SNAPSHOT}
)
# The service account named in the audit row of a command run.
_COMMAND_ACCOUNT: Final = "papaia-ctl"
_PROJECT_PREFIX: Final = "project:"
# PAPAIA_ERASURE_TARGET of the core: no journal of Data was ever at a backup target.
NO_TARGET: Final = "none"

# What the local copy of the journal can vouch for after a restore without a target.
type LocalCopy = Literal["complete", "behind", "missing"]


class ForeignEntryError(ValueError):
    """A journal line Data does not write; the replay stops at it."""


class ReplayStore(Protocol):
    """The side of the personal-area store a replay works on (`papaia_data.me.store`)."""

    async def erasure_seq(self) -> int: ...
    async def reapply_erase(self, seq: int, project_id: str) -> int: ...


def project_of(entry: JournalEntry) -> str:
    """The project an `erase` line of Data names; anything else raises ForeignEntryError."""
    if entry.kind is not Kind.ERASE or not entry.object_ref.startswith(_PROJECT_PREFIX):
        raise ForeignEntryError("not a line of Data")
    project_id = entry.object_ref[len(_PROJECT_PREFIX) :]
    try:
        project_ref(project_id)
    except ValueError:
        raise ForeignEntryError("not a project id") from None
    return project_id


class ErasureState:
    """The journal, the applied seq of `data-db` as last read, and the kit's start check.

    The kit calls the applied seq and its handlers synchronously; they run in
    worker threads, and the database work is handed back to the event loop.
    The value is read again before every check, replay and lifecycle action.
    An unreadable database leaves it unknown, which is never ready.
    """

    def __init__(
        self,
        journal: ErasureJournal,
        store: ReplayStore,
        *,
        audit: AuditSink,
        callers: Iterable[str] = DEFAULT_CALLERS,
    ) -> None:
        self.journal = journal
        self._store = store
        self._audit = audit
        self._callers = tuple(callers)
        self._applied: int | None = None
        self.gate = StartGate(journal, self._applied_seq, audit=audit, writer=WRITER)

    def _applied_seq(self) -> int:
        if self._applied is None:
            raise LookupError("applied seq not read")
        return self._applied

    async def _load(self) -> None:
        try:
            self._applied = await self._store.erasure_seq()
        except Exception:  # noqa: BLE001 - any failure leaves the state unknown
            log.error("applied seq of the erasure journal not readable")
            self._applied = None

    async def check(self) -> StateEpochCheck:
        """Compare `data-db` with the journal: at start and when the kit asks again."""
        await self._load()
        result = await asyncio.to_thread(self.gate.check)
        _log_check(result)
        return result

    async def check_if_due(self) -> None:
        """Once a minute: a provisional result is checked again after 15 minutes."""
        last = self.gate.last
        if last is not None and last.recheck_after is None:
            return
        await self._load()
        result = await asyncio.to_thread(self.gate.check_if_due)
        if result is not None:
            _log_check(result)

    async def _apply(self, entry: JournalEntry) -> None:
        project_id = project_of(entry)
        await self._store.reapply_erase(entry.seq, project_id)
        self._applied = max(entry.seq, self._applied or 0)

    def _handler(self, loop: asyncio.AbstractEventLoop) -> Callable[[JournalEntry], None]:
        def apply(entry: JournalEntry) -> None:
            _on_loop(loop, self._apply(entry))

        return apply

    async def handle_lifecycle(
        self, body: bytes, *, caller: str | None, correlation_id: str | None
    ) -> LifecycleResponse:
        """`erasure-replay` or `post-restore` for the core start gate (kit `LifecycleHandler`)."""
        await self._load()
        handler = LifecycleHandler(
            journal=self.journal,
            gate=self.gate,
            applied_seq=self._applied_seq,
            apply_entry=self._handler(asyncio.get_running_loop()),
            audit=self._audit,
            writer=WRITER,
            # Data holds no delegations and no state a restore must reset.
            post_restore=None,
            allowed_callers=self._callers,
        )
        return await asyncio.to_thread(
            handler.handle, body, caller=caller, correlation_id=correlation_id
        )

    async def replay(
        self, trigger: str, correlation_id: str | None, *, local_dir: Path | None = None
    ) -> int:
        """`erasure-replay` of the core: 0 done, 1 failed (Data stays down), 2 wrong call.

        With `local_dir` the core keeps no journal at a backup target
        (`NO_TARGET`): the local copy in that folder is applied, as far as it
        goes, and the row on standard output says what it was worth.
        """
        cid = accept_correlation_id(correlation_id)
        try:
            run = ReplayTrigger(trigger)
        except ValueError:
            run = None
        if run not in _COMMAND_TRIGGERS:
            log.error("erasure-replay: unknown trigger")
            return 2
        assert run is not None  # noqa: S101 - narrowed by the set above
        count: int | None = None
        copy: LocalCopy | None = None
        applied = 0
        try:
            entries: Sequence[JournalEntry]
            if local_dir is None:
                read = await asyncio.to_thread(self.journal.entries, correlation_id=cid)
                if read.provisional:
                    # Never replay against a part of the journal: the target decides.
                    raise JournalUnavailableError("backup target not reachable")
                entries = read.entries
            else:
                entries = await asyncio.to_thread(read_journal, JOURNAL_MODULE, [local_dir])
            await self._load()
            applied = self._applied_seq()
            start = applied
            if local_dir is not None:
                copy = _local_copy(entries, applied)
                if entries:
                    # Every line of the copy, not only those above the stored position: a
                    # journal that began anew counts below it, and erasing again changes
                    # nothing.
                    start = min(applied, entries[0].seq - 1)
            result = await asyncio.to_thread(
                replay,
                entries,
                applied_seq=start,
                handler=self._handler(asyncio.get_running_loop()),
                trigger=run,
            )
            count = result.applied
            if local_dir is None:  # the mark speaks of the target, which was read
                await asyncio.to_thread(self.journal.acknowledge_renumbering, correlation_id=cid)
        except Exception as exc:  # noqa: BLE001 - the core keeps Data down and runs it again
            code, _ = failure_code(exc)
            log.error("erasure-replay failed (%s); Data stays down", type(exc).__name__)
            row = audit_submission(
                event="erasure_replayed",
                result="error",
                writer=WRITER,
                correlation_id=cid,
                module=JOURNAL_MODULE,
                time=format_at(_now()),
                service_account=_COMMAND_ACCOUNT,
                error_code=code,
                count=count,
            )
            await asyncio.to_thread(self._audit, row)
            return 1
        if copy is None:
            row = erasure_replayed_event(
                result,
                module=JOURNAL_MODULE,
                writer=WRITER,
                correlation_id=cid,
                service_account=_COMMAND_ACCOUNT,
            )
            await asyncio.to_thread(self._audit, row)
        else:
            row = audit_submission(
                event="erasure_replayed",
                result="allowed",
                writer=WRITER,
                correlation_id=cid,
                module=JOURNAL_MODULE,
                time=format_at(_now()),
                service_account=_COMMAND_ACCOUNT,
                # Behind is measured against the stored position, not the start of the run.
                detail={**replay_detail(result), "journal_behind": result.journal_end < applied},
            )
            await asyncio.to_thread(self._audit, row)
            _report_local_copy(row, copy)
        log.info("erasure-replay (%s): %d lines applied again", run.value, result.applied)
        return 0


def _now() -> datetime:
    return datetime.now(UTC)


def _local_copy(entries: Sequence[JournalEntry], applied: int) -> LocalCopy:
    """Complete when the copy does not end before the restored database."""
    if not entries:
        return "missing"
    return "complete" if entries[-1].seq >= applied else "behind"


def _report_local_copy(row: Mapping[str, object], copy: LocalCopy) -> None:
    """The row with the two fields the core reads, as one JSON line on standard output.

    The audit format has no field for them, so the row in the outbox goes without.
    """
    detail = row["detail"]
    assert isinstance(detail, dict)  # noqa: S101 - built just before
    marked = {**row, "detail": {**detail, "source": "local_copy", "local_copy": copy}}
    sys.stdout.write(json.dumps(marked, separators=(",", ":"), sort_keys=True) + "\n")
    sys.stdout.flush()
    if copy != "complete":
        log.warning("erasure-replay: the local copy of the journal is %s", copy)


def _on_loop[T](loop: asyncio.AbstractEventLoop, work: Awaitable[T]) -> T:
    """Run `work` on the event loop from a worker thread and wait for it."""

    async def run() -> T:
        return await work

    return asyncio.run_coroutine_threadsafe(run(), loop).result()


def _log_check(result: StateEpochCheck) -> None:
    if result.message:
        # Operator sentence of the kit (German), with numbers only.
        log.error(
            "%s (module %s, state %s, backlog %d)",
            result.message,
            result.module,
            result.state.value,
            result.backlog,
        )


class StartGateMiddleware:
    """Refuses every request except the probes while the service is behind its journal."""

    def __init__(self, app: ASGIApp, gate: StartGate) -> None:
        self.app = app
        self.gate = gate

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in EXEMPT_PATHS or self.gate.ready:
            await self.app(scope, receive, send)
            return
        headers: Mapping[bytes, bytes] = dict(scope.get("headers") or [])
        raw = headers.get(CORRELATION_HEADER.lower().encode("ascii"), b"")
        envelope = ModuleNotReadyError(self.gate.last).envelope(
            raw.decode("latin-1") if raw else None
        )
        response = JSONResponse(
            envelope.to_dict(),
            status_code=503,
            headers={**envelope.http_headers(), "Cache-Control": "no-store"},
        )
        await response(scope, receive, send)
