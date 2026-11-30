"""Static checks of the dev environment; live smoke test with DATA_DEV_SMOKE=1."""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DEV = ROOT / "deploy" / "compose" / "dev"
sys.path.insert(0, str(DEV / "keycloak"))

import realm  # noqa: E402

# The four realm roles of the manifest (d&a 1.2, RE-04).
SPEC_ROLES = {"data-member", "data-author", "data-reviewer", "data-admin"}


def _compose() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((DEV / "docker-compose.yml").read_text())
    return data


def test_images_pinned_as_in_core() -> None:
    images = {s["image"] for s in _compose()["services"].values()}
    assert images == {"postgres:18.3", "quay.io/keycloak/keycloak:26.7.0"}


def test_ports_bind_to_loopback_only() -> None:
    for service in _compose()["services"].values():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:")


def test_realm_has_the_four_roles_and_one_user_each() -> None:
    built = realm.build("pw", "secret")
    roles = {r["name"] for r in built["roles"]["realm"]}
    assert roles == SPEC_ROLES
    assert sorted(u["realmRoles"][0] for u in built["users"]) == sorted(SPEC_ROLES)
    assert built["accessTokenLifespan"] <= 300


def test_realm_roles_reach_the_flat_roles_claim() -> None:
    # The check chain reads the module roles from `roles` only (PLT-14-A3).
    built = realm.build("pw", "secret")
    for client in built["clients"]:
        mappers = {m["name"]: m for m in client["protocolMappers"]}
        config = mappers["realm-roles"]["config"]
        assert mappers["realm-roles"]["protocolMapper"] == "oidc-usermodel-realm-role-mapper"
        assert (config["claim.name"], config["multivalued"]) == ("roles", "true")
        assert config["access.token.claim"] == "true"


def test_users_are_synthetic() -> None:
    for user in realm.build("pw", "secret")["users"]:
        assert user["email"].endswith("@example.invalid")


def _env() -> dict[str, str]:
    out = {}
    for line in (DEV / ".env").read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


@pytest.mark.skipif(os.environ.get("DATA_DEV_SMOKE") != "1", reason="needs make dev-up")
@pytest.mark.parametrize(("username", "role"), [(u[0], u[3]) for u in realm.USERS])
def test_live_token_per_role(username: str, role: str) -> None:
    env = _env()
    port = env.get("DATA_DEV_KC_PORT", "56580")
    url = f"http://localhost:{port}/realms/{realm.REALM}/protocol/openid-connect/token"
    body = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": realm.CLI_CLIENT_ID,
            "username": username,
            "password": env["DATA_DEV_USER_PASSWORD"],
        }
    ).encode()
    with urllib.request.urlopen(url, data=body, timeout=10) as resp:  # noqa: S310
        token = json.load(resp)["access_token"]
    payload = token.split(".")[1]
    claims = json.loads(__import__("base64").urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    aud = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    assert realm.CLIENT_ID in aud
    assert role in claims["roles"]
    assert claims["exp"] - claims["iat"] <= 300
