"""Hardening of the add-on package (DAT-27-A1, A2, A4; d&a 1.1).

- A1: no service publishes a host port; `data` runs as the account of the
  core's configuration directory (the owner of the erasure journal the core
  binds in), read-only, without capabilities and with `no-new-privileges`.
- A2: every secret in an `.env.example` is a placeholder.
- A4: the development client with the password grant lives only in the realm
  of the development environment; the add-on names only Data's two clients
  of the stack realm and nothing of the development realm.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "deploy" / "papaia-addon"
DEV_KEYCLOAK = ROOT / "deploy" / "compose" / "dev" / "keycloak"
sys.path.insert(0, str(DEV_KEYCLOAK))

import realm  # noqa: E402

PLACEHOLDERS = {"CHANGE_ME", "GENERATE_SECRET", ""}
SECRET_NAME = re.compile(r"PASSWORD|SECRET|API_KEY|TOKEN|PRIVATE")
STACK_CLIENTS = {"papaia-data-ui", "papaia-data"}


def _yaml(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def _env(path: Path) -> dict[str, str]:
    pairs = (
        line.split("=", 1)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    return {name.strip(): value.strip() for name, value in pairs}


def test_no_service_publishes_a_port_and_data_runs_hardened() -> None:
    services = _yaml(ADDON / "docker-compose.yml")["services"]
    for name, service in services.items():
        assert "ports" not in service, name
        assert service.get("read_only") is True, name
        assert service.get("cap_drop") == ["ALL"], name
        assert "no-new-privileges:true" in service.get("security_opt", []), name
        assert "privileged" not in service, name
        assert service.get("network_mode") != "host", name
    data = services["data"]
    assert data["user"] == "${UID:-1000}:${GID:-1000}"
    assert "cap_add" not in data


def test_every_secret_of_an_env_example_is_a_placeholder() -> None:
    examples = [ROOT / ".env.example", ADDON / ".env.example"]
    secrets = {
        f"{path.relative_to(ROOT)}:{name}": value
        for path in examples
        for name, value in _env(path).items()
        if SECRET_NAME.search(name)
    }
    assert secrets
    assert {k: v for k, v in secrets.items() if v not in PLACEHOLDERS} == {}


def test_the_password_grant_client_lives_only_in_the_development_realm() -> None:
    built = realm.build("pw", "secret")
    password_clients = {
        c["clientId"] for c in built["clients"] if c.get("directAccessGrantsEnabled")
    }
    assert password_clients == {realm.CLI_CLIENT_ID}
    # The stack realm is `papaia` (DATA_IDENTITY_URL .../realms/papaia).
    assert built["realm"] != "papaia"
    assert "/realms/papaia" in _env(ADDON / ".env.example")["DATA_IDENTITY_INTERNAL_URL"]


def test_the_add_on_names_only_the_clients_of_data_in_the_stack_realm() -> None:
    manifest = _yaml(ADDON / "papaia-app.yaml")
    assert {k["client"] for k in manifest["client_keys"]} == STACK_CLIENTS
    for path in sorted(p for p in ADDON.rglob("*") if p.is_file()):
        text = path.read_text(encoding="utf-8")
        assert realm.CLI_CLIENT_ID not in text, path.name
        assert realm.REALM not in text, path.name
        assert "directAccessGrants" not in text, path.name
        assert "grant_type=password" not in text, path.name
