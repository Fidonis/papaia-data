"""`/healthz` and `/readyz` of the service `data` (contract exposes.md, Health)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable

import pytest
from fastapi.testclient import TestClient
from identity_double import FakeIssuer, wire
from jsonschema import Draft202012Validator
from papaia_kit._resources import schemas_dir

from papaia_data.app import create_app
from papaia_data.health import HealthMonitor

HEALTHZ_SCHEMA = json.loads((schemas_dir() / "healthz.v1.schema.json").read_text(encoding="utf-8"))


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Probe:
    """A probe whose answer the test sets; counts its calls."""

    def __init__(self, answer: bool = True) -> None:
        self.answer = answer
        self.calls = 0

    async def __call__(self) -> bool:
        self.calls += 1
        return self.answer


def _client(
    database: Callable[[], Awaitable[bool]],
    identity: Callable[[], Awaitable[bool]],
    clock: FakeClock | None = None,
    timeout: float = 1.0,
) -> TestClient:
    monitor = HealthMonitor(
        database=database,
        identity=identity,
        clock=clock or FakeClock(),
        timeout=timeout,
    )
    return TestClient(create_app(wire(monitor, FakeIssuer(clock or FakeClock()))))


def _valid(body: object) -> None:
    errors = list(Draft202012Validator(HEALTHZ_SCHEMA).iter_errors(body))
    assert not errors, [e.message for e in errors]


def test_healthz_ok_when_database_and_identity_answer() -> None:
    response = _client(Probe(), Probe()).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    _valid(response.json())


def test_healthz_degraded_without_identity_service() -> None:
    response = _client(Probe(), Probe(answer=False)).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "degraded"}
    _valid(response.json())


def test_healthz_down_without_database() -> None:
    response = _client(Probe(answer=False), Probe()).get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "down"}
    _valid(response.json())


@pytest.mark.parametrize(
    ("database", "identity", "code", "status"),
    [
        (True, True, 200, "ok"),
        (True, False, 503, "degraded"),
        (False, True, 503, "down"),
        (False, False, 503, "down"),
    ],
)
def test_readyz_is_ready_only_when_everything_answers(
    database: bool, identity: bool, code: int, status: str
) -> None:
    response = _client(Probe(database), Probe(identity)).get("/readyz")
    assert response.status_code == code
    assert response.json() == {"status": status}
    _valid(response.json())


def test_a_failing_probe_counts_as_unreachable_and_names_no_reason() -> None:
    async def broken() -> bool:
        raise OSError("connection refused by data-db:5432")

    response = _client(broken, Probe()).get("/healthz")
    assert response.status_code == 503
    assert response.text == '{"status":"down"}'


def test_a_hanging_probe_is_cut_off() -> None:
    async def hanging() -> bool:
        await asyncio.sleep(5)
        return True

    response = _client(Probe(), hanging, timeout=0.05).get("/healthz")
    assert response.json() == {"status": "degraded"}


def test_results_are_reused_within_the_interval() -> None:
    clock = FakeClock()
    database, identity = Probe(), Probe()
    client = _client(database, identity, clock)
    client.get("/healthz")
    client.get("/readyz")
    client.get("/healthz")
    assert (database.calls, identity.calls) == (1, 1)
    clock.now += HealthMonitor.INTERVAL + 0.1
    database.answer = False
    assert client.get("/healthz").json() == {"status": "down"}
    assert (database.calls, identity.calls) == (2, 2)


def test_health_answers_are_not_cached_by_intermediaries() -> None:
    response = _client(Probe(), Probe()).get("/healthz")
    assert response.headers["cache-control"] == "no-store"


def test_health_accepts_get_only() -> None:
    client = _client(Probe(), Probe())
    assert client.post("/healthz").status_code == 405
    assert client.delete("/readyz").status_code == 405


# "/" is the overview of the interface (test_ui_shell.py), behind the sign-in.
@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/api/v1", "/mcp"])
def test_nothing_else_is_served(path: str) -> None:
    assert _client(Probe(), Probe()).get(path).status_code == 404


class SlowProbe(Probe):
    """A probe that yields to the event loop before it answers."""

    async def __call__(self) -> bool:
        self.calls += 1
        await asyncio.sleep(0.05)
        return self.answer


def test_concurrent_requests_share_one_refresh() -> None:
    clock = FakeClock()
    database, identity = SlowProbe(), SlowProbe()
    monitor = HealthMonitor(database=database, identity=identity, clock=clock, timeout=1.0)

    async def burst() -> list[str]:
        return list(await asyncio.gather(*(monitor.status() for _ in range(20))))

    assert asyncio.run(burst()) == ["ok"] * 20
    assert (database.calls, identity.calls) == (1, 1)
    clock.now += HealthMonitor.INTERVAL + 0.1
    assert asyncio.run(burst()) == ["ok"] * 20
    assert (database.calls, identity.calls) == (2, 2)
