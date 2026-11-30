"""Protection of the source systems: limits and a lock per source (d&a 1.7, F-D07; GV-14).

Per catalog entry: at most `max_rows` rows in a result, `timeout_s` seconds
per call and `concurrent` calls at the same time. Per person (`sub`), over
every source: at most `person_concurrent` calls at the same time and
`person_per_minute` calls in any 60 s. The annex values are the defaults and
also the upper bounds: an administrator may tighten them, never widen them.

A call beyond a limit is refused before it reaches the source with
`rate_limited` (429) and a retry hint in seconds; a refused call holds no place
and does not count for the minute. A locked source refuses new calls with
`source_locked`, and locking aborts its running calls at once (their sockets
are shut down), well within the 10 s of GV-14. The lock is Data's first stage;
the lock at the tool server stays the decisive one.

The numbers are limits of this process; Data runs as exactly one process in
the first release. Settings change at run time with `apply` (no restart);
`papaia_data.sources.routes` stores them first and writes the audit row.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from papaia_kit.errors import ErrorClass

from papaia_data.sources.errors import SourceError
from papaia_data.sources.mcp import Abort

__all__ = [
    "DEFAULT_LIMITS",
    "InvalidSetting",
    "Limits",
    "Permit",
    "Protection",
    "SourceLock",
    "SourceSetting",
    "lock_reason",
]

MAX_ROWS: Final = 10_000
MAX_TIMEOUT_S: Final = 30
MAX_CONCURRENT: Final = 4
PERSON_CONCURRENT: Final = 2
MAX_PERSON_CONCURRENT: Final = 4
PERSON_PER_MINUTE: Final = 60
MAX_PERSON_PER_MINUTE: Final = 600
MAX_REASON: Final = 200
# Hint of a busy source or person: a short wait, not the end of a minute.
BUSY_RETRY_S: Final = 5
_WINDOW_S: Final = 60.0
_SWEEP_AT: Final = 1024


class InvalidSetting(ValueError):  # noqa: N818 - a refused setting, answered as 422
    """A limit or a lock reason outside its rule; names the field, never the value."""


def _bounded(value: object, name: str, upper: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= upper:
        raise InvalidSetting(f"{name}: an integer from 1 to {upper}")
    return value


@dataclass(frozen=True)
class Limits:
    """The limits of one source."""

    max_rows: int
    timeout_s: int
    concurrent: int

    def __post_init__(self) -> None:
        _bounded(self.max_rows, "max_rows", MAX_ROWS)
        _bounded(self.timeout_s, "timeout_s", MAX_TIMEOUT_S)
        _bounded(self.concurrent, "concurrent", MAX_CONCURRENT)

    @classmethod
    def from_body(cls, body: object) -> Limits:
        """Exactly the three fields, each within its bound."""
        if not isinstance(body, Mapping):
            raise InvalidSetting("limits: an object")
        fields = {"max_rows", "timeout_s", "concurrent"}
        if set(body) != fields:
            raise InvalidSetting("limits: exactly max_rows, timeout_s and concurrent")
        return cls(
            max_rows=_bounded(body["max_rows"], "max_rows", MAX_ROWS),
            timeout_s=_bounded(body["timeout_s"], "timeout_s", MAX_TIMEOUT_S),
            concurrent=_bounded(body["concurrent"], "concurrent", MAX_CONCURRENT),
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "max_rows": self.max_rows,
            "timeout_s": self.timeout_s,
            "concurrent": self.concurrent,
        }


DEFAULT_LIMITS: Final = Limits(
    max_rows=MAX_ROWS, timeout_s=MAX_TIMEOUT_S, concurrent=MAX_CONCURRENT
)


def lock_reason(value: object) -> str:
    """The reason of a lock: one line of 1 to 200 printable characters."""
    if not isinstance(value, str):
        raise InvalidSetting("reason: text")
    text = value.strip()
    if not 1 <= len(text) <= MAX_REASON or not text.isprintable():
        raise InvalidSetting(f"reason: one line of 1 to {MAX_REASON} characters")
    return text


@dataclass(frozen=True)
class SourceLock:
    """Who locked a source, when and why (the reason is shown, never audited)."""

    since: datetime
    reason: str
    by: str


@dataclass(frozen=True)
class SourceSetting:
    """Limits and lock of one source, with the last change."""

    limits: Limits = DEFAULT_LIMITS
    lock: SourceLock | None = None
    changed_by: str | None = None
    changed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        lock = self.lock
        return {
            "limits": self.limits.to_dict(),
            "locked": lock is not None,
            "lock": None
            if lock is None
            else {"since": _iso(lock.since), "reason": lock.reason, "by": lock.by},
            "changed_by": self.changed_by,
            "changed_at": None if self.changed_at is None else _iso(self.changed_at),
        }


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


@dataclass
class Permit:
    """The place of one admitted call; `release` gives it back (also as a context manager)."""

    entry_id: str
    sub: str
    limits: Limits
    abort: Abort
    _owner: Protection = field(repr=False)
    _released: bool = field(default=False, repr=False)

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._owner._release(self)

    def __enter__(self) -> Permit:
        return self

    def __exit__(self, *_: object) -> None:
        self.release()


class Protection:
    """Admission of source calls in this process; thread-safe."""

    def __init__(
        self,
        *,
        person_concurrent: int = PERSON_CONCURRENT,
        person_per_minute: int = PERSON_PER_MINUTE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.person_concurrent = _bounded(
            person_concurrent, "person_concurrent", MAX_PERSON_CONCURRENT
        )
        self.person_per_minute = _bounded(
            person_per_minute, "person_per_minute", MAX_PERSON_PER_MINUTE
        )
        self._clock = clock
        self._lock = threading.Lock()
        self._settings: dict[str, SourceSetting] = {}
        self._running: dict[str, set[int]] = {}
        self._permits: dict[int, Permit] = {}
        self._by_person: dict[str, int] = {}
        self._minute: dict[str, deque[float]] = {}

    def setting(self, entry_id: str) -> SourceSetting:
        with self._lock:
            return self._settings.get(entry_id, SourceSetting())

    def running(self, entry_id: str) -> int:
        with self._lock:
            return len(self._running.get(entry_id, ()))

    def load(self, settings: Mapping[str, SourceSetting]) -> None:
        """The stored settings, at start; a lock among them applies at once."""
        for entry_id, setting in settings.items():
            self.apply(entry_id, setting)

    def apply(self, entry_id: str, setting: SourceSetting) -> int:
        """Use `setting` from the next call on; returns the running calls a lock aborted."""
        with self._lock:
            self._settings[entry_id] = setting
            aborted = (
                [self._permits[key] for key in self._running.get(entry_id, ())]
                if setting.lock is not None
                else []
            )
        for permit in aborted:
            permit.abort.trigger()
        return len(aborted)

    def admit(self, entry_id: str, sub: str, correlation_id: str) -> Permit:
        """A place for one call of `sub` to `entry_id`, or `SourceError` without any change."""
        with self._lock:
            setting = self._settings.get(entry_id, SourceSetting())
            if setting.lock is not None:
                raise SourceError(ErrorClass.UPSTREAM_UNAVAILABLE, "source_locked", correlation_id)
            now = self._clock()
            window = self._window(sub, now)
            if len(window) >= self.person_per_minute:
                wait = max(1, math.ceil(window[0] + _WINDOW_S - now))
                raise _busy("person_rate", correlation_id, wait)
            if self._by_person.get(sub, 0) >= self.person_concurrent:
                raise _busy("person_busy", correlation_id, BUSY_RETRY_S)
            running = self._running.setdefault(entry_id, set())
            if len(running) >= setting.limits.concurrent:
                raise _busy("source_busy", correlation_id, BUSY_RETRY_S)
            permit = Permit(entry_id, sub, setting.limits, Abort(), self)
            running.add(id(permit))
            self._permits[id(permit)] = permit
            self._by_person[sub] = self._by_person.get(sub, 0) + 1
            window.append(now)
            self._minute[sub] = window
            return permit

    def _window(self, sub: str, now: float) -> deque[float]:
        """The calls of `sub` within the last minute; forgets persons without any."""
        if len(self._minute) > _SWEEP_AT:
            for other in [k for k, v in self._minute.items() if not v or v[-1] <= now - _WINDOW_S]:
                del self._minute[other]
        window = self._minute.get(sub, deque())
        while window and window[0] <= now - _WINDOW_S:
            window.popleft()
        if not window:
            self._minute.pop(sub, None)
        return window

    def _release(self, permit: Permit) -> None:
        with self._lock:
            running = self._running.get(permit.entry_id, set())
            running.discard(id(permit))
            if not running:
                self._running.pop(permit.entry_id, None)
            self._permits.pop(id(permit), None)
            left = self._by_person.get(permit.sub, 1) - 1
            if left > 0:
                self._by_person[permit.sub] = left
            else:
                self._by_person.pop(permit.sub, None)


def _busy(reason: str, correlation_id: str, seconds: int) -> SourceError:
    return SourceError(ErrorClass.RATE_LIMITED, reason, correlation_id, retry_after=seconds)
