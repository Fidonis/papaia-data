"""Health of the service `data` (kit contract exposes.md, section Health).

The state is derived from two probes: the database (without it nothing works:
`down`) and the identity service (without it nobody can sign in: `degraded`).
Probe results are kept for `HealthMonitor.INTERVAL` seconds, so a burst of
health requests never turns into a burst of connections. A probe that raises
or does not answer within the timeout counts as unreachable; the reason is not
reported, the body carries the state only.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import ssl
import struct
import time
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Literal

import httpx2

from papaia_data.config import Settings

type Probe = Callable[[], Awaitable[bool]]
type Status = Literal["ok", "degraded", "down"]

# PostgreSQL SSLRequest: length 8, request code 80877103. Every server answers
# with one byte, `S` or `N`, before any authentication.
_SSL_REQUEST = struct.pack("!ii", 8, 80877103)
_PROBE_TIMEOUT = 2.0
_MAX_DISCOVERY = 64 * 1024


class HealthMonitor:
    INTERVAL = 5.0

    def __init__(
        self,
        database: Probe,
        identity: Probe,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = _PROBE_TIMEOUT,
    ) -> None:
        self._database = database
        self._identity = identity
        self._clock = clock
        self._timeout = timeout
        self._checked_at: float | None = None
        self._result: tuple[bool, bool] = (False, False)
        # One refresh at a time: requests arriving while it runs wait for it
        # and share its result instead of starting probes of their own. An
        # asyncio lock belongs to one event loop; a new loop gets a new lock.
        self._refresh: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None

    def _lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._refresh is None or self._refresh[0] is not loop:
            self._refresh = (loop, asyncio.Lock())
        return self._refresh[1]

    def _fresh(self) -> bool:
        return self._checked_at is not None and self._clock() - self._checked_at < self.INTERVAL

    async def _ask(self, probe: Probe) -> bool:
        try:
            return await asyncio.wait_for(probe(), self._timeout) is True
        except Exception:  # noqa: BLE001 - any failure means "not reachable"
            return False

    async def reachable(self) -> tuple[bool, bool]:
        """(database, identity service) reachable, at most INTERVAL seconds old."""
        if self._fresh():
            return self._result
        async with self._lock():
            if not self._fresh():
                database, identity = await asyncio.gather(
                    self._ask(self._database), self._ask(self._identity)
                )
                self._result = (database, identity)
                self._checked_at = self._clock()
        return self._result

    async def status(self) -> Status:
        database, identity = await self.reachable()
        if not database:
            return "down"
        return "ok" if identity else "degraded"


def database_probe(settings: Settings) -> Probe:
    """True when a PostgreSQL server answers at the configured address."""

    async def probe() -> bool:
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(settings.db_host, settings.db_port), _PROBE_TIMEOUT
            )
            writer.write(_SSL_REQUEST)
            await writer.drain()
            answer = await asyncio.wait_for(reader.readexactly(1), _PROBE_TIMEOUT)
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            return False
        finally:
            if writer is not None:
                writer.close()
                with contextlib.suppress(OSError, TimeoutError):
                    await asyncio.wait_for(writer.wait_closed(), _PROBE_TIMEOUT)
        return answer in (b"S", b"N")

    return probe


def identity_probe(settings: Settings) -> Probe:
    """True when the identity service publishes the discovery document of the
    configured issuer. The document is fetched from `settings.discovery_url`
    (the internal address inside the stack, else the issuer itself); its
    `issuer` must equal DATA_IDENTITY_URL exactly. Proxies from the environment
    are not used; the CA file comes from SSL_CERT_FILE, as for every TLS client
    of the platform."""
    url = settings.discovery_url

    async def probe() -> bool:
        try:
            async with httpx2.AsyncClient(
                timeout=_PROBE_TIMEOUT,
                trust_env=False,
                follow_redirects=False,
                verify=ssl.create_default_context(),
            ) as client:
                response = await client.get(url)
        except (httpx2.HTTPError, OSError, ssl.SSLError):
            return False
        if response.status_code != HTTPStatus.OK or len(response.content) > _MAX_DISCOVERY:
            return False
        try:
            document = json.loads(response.content)
        except ValueError:
            return False
        return isinstance(document, dict) and document.get("issuer") == settings.identity_url

    return probe
