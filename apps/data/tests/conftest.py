"""Shared fixtures: the identity service double and the wiring of the service."""

from __future__ import annotations

from pathlib import Path

import pytest
from identity_double import FakeClock, FakeIssuer, wire

from papaia_data.app import Services
from papaia_data.health import HealthMonitor
from papaia_data.identity.oidc import Identity


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def issuer(clock: FakeClock) -> FakeIssuer:
    return FakeIssuer(clock)


@pytest.fixture
def identity(services: Services) -> Identity:
    return services.sign_in.identity


@pytest.fixture
def services(issuer: FakeIssuer, clock: FakeClock) -> Services:
    async def up() -> bool:
        return True

    return wire(HealthMonitor(database=up, identity=up, clock=clock), issuer)


@pytest.fixture
def tmp_keys(tmp_path: Path) -> Path:
    folder = tmp_path / "keys"
    folder.mkdir(mode=0o700)
    return folder
