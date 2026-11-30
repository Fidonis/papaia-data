"""The declaration of Data for the personal area and its `exposes` entry (D-08, PLT-57).

The service answers from `papaia_data.me.declaration.DECLARATION`; the core
renders the personal area from `personal_settings:` of the add-on manifest.
Both must be the same; the kit suite me-v2 (`test_me_api.py`) checks the
declaration against the contract schema.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from papaia_kit.conformance.me_v2 import load_me_declaration

from papaia_data.authz import ME_RULES
from papaia_data.me.declaration import DECLARATION, GROUPS

MANIFEST = Path(__file__).resolve().parents[3] / "deploy" / "papaia-addon" / "papaia-app.yaml"


def _manifest() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    return loaded


def test_the_manifest_declares_what_the_service_answers() -> None:
    assert load_me_declaration(MANIFEST) == DECLARATION


def test_the_exposes_entry_of_kind_me_names_the_api_of_the_service() -> None:
    (entry,) = [e for e in _manifest()["exposes"] if e.get("kind") == "me"]
    assert entry["id"] == DECLARATION["exposes"] == "data.me"
    assert entry["identity"] == ["person"]
    # No audience of its own: the personal area calls with a token for papaia-data.
    assert entry["audience"] == "papaia-data"
    assert entry["address"] == {"service": "data", "port": 8080, "path": "/api/v1/me"}


def test_every_path_of_the_declaration_is_a_route_of_the_service() -> None:
    routes = {(rule.method, rule.path) for rule in ME_RULES}
    data = DECLARATION["data"]
    assert ("GET", data["summary"]) in routes
    assert ("GET", data["export"]) in routes
    for category in data["categories"]:
        if category["erasure"] != "none":
            assert ("POST", category["erasure_endpoint"]) in routes
    assert ("GET", "/api/v1/me") in routes
    assert ("PUT", "/api/v1/me/{group}") in routes


def test_the_projects_are_deleted_by_the_person_and_definitions_stay() -> None:
    modes = {c["id"]: c["erasure"] for c in DECLARATION["data"]["categories"]}
    assert modes == {"projects": "self", "definitions": "none", "used_definitions": "none"}


def test_the_group_needs_no_fresh_sign_in_and_has_one_editable_setting() -> None:
    (group,) = GROUPS.values()
    assert group.get("kind", "settings") == "settings"
    assert not group.get("sensitive", False)
    assert [s["key"] for s in group["settings"]] == ["start_page"]
