"""Install and uninstall the add-on in a test stack of the core (DAT-29-A2/A3, PLT-31).

Needs a checkout of the core (`PAPAIA_CORE`, contract generation 12 or later)
and runs with `make test-core PAPAIA_CORE=<path>`. The core is copied with
`git archive` first, so its checkout is never written to.
"""

from __future__ import annotations

import json
import os
import subprocess
import tarfile
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.core

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "deploy" / "papaia-addon"
SCRIPT = Path(__file__).with_name("core_install.py")
ROLES = {"data-member", "data-author", "data-reviewer", "data-admin"}


@pytest.fixture(scope="module")
def outcome(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    source = os.environ.get("PAPAIA_CORE")
    if not source:
        pytest.fail("PAPAIA_CORE must name a checkout of the core (make test-core)")
    base = tmp_path_factory.mktemp("core")
    archive = base / "core.tar"
    subprocess.run(
        ["git", "-C", source, "archive", "--format=tar", "-o", str(archive), "HEAD"], check=True
    )
    core = base / "repo"
    with tarfile.open(archive) as tar:
        tar.extractall(core, filter="data")
    work = base / "work"
    work.mkdir()
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(base / "venv")}
    env.pop("VIRTUAL_ENV", None)
    run = subprocess.run(
        [
            "uv", "run", "--locked", "--quiet", "--project", str(core / "tools"),
            "python", str(SCRIPT), str(core), str(ADDON), str(work),
        ],
        capture_output=True,
        text=True,
        env=env,
        stdin=subprocess.DEVNULL,
        check=False,
    )  # fmt: skip
    assert run.returncode == 0, run.stderr[-4000:]
    result: dict[str, Any] = json.loads(run.stdout.strip().splitlines()[-1])
    return result


def test_install_registers_the_active_add_on(outcome: dict[str, Any]) -> None:
    assert outcome["install_exit"] == 0
    assert outcome["installed"] == [{"name": "papaia-data", "active": True}]


def test_install_seeds_the_configuration_with_a_generated_password(
    outcome: dict[str, Any],
) -> None:
    assert outcome["generated_password"] is True
    assert {"DATA_DB_PASSWORD", "DATA_IDENTITY_URL", "PAPAIA_DATA_IMAGE"} <= set(
        outcome["env_keys"]
    )
    assert outcome["addon_dir_untouched"] is True


def test_the_catalog_lists_data_without_a_hand_written_entry(outcome: dict[str, Any]) -> None:
    # Installed, not started: the module list shows Data with its state and address.
    # Core 1.10.0 renders every `exposes` entry of the manifest, not only the interface.
    catalog = {entry["id"]: entry for entry in outcome["catalog"]}
    assert set(catalog) == {"data.console", "data.metrics", "data.me"}
    assert catalog["data.console"] == {
        "id": "data.console",
        "kind": "ui",
        "state": "stopped",
        "public_urls": ["https://data.papaia.example/"],
    }
    for entry in catalog.values():
        assert entry["state"] == "stopped", entry["id"]
        if entry["kind"] != "ui":
            assert entry["public_urls"] == [], entry["id"]


def test_the_core_finds_the_add_on_compatible(outcome: dict[str, Any]) -> None:
    assert outcome["check_exit"] == 0
    # One row per compatibility axis; every axis must be satisfied.
    assert outcome["check"]
    assert {(r["name"], r["status"]) for r in outcome["check"]} == {("papaia-data", "OK")}


def test_realm_objects_come_from_the_core_template(outcome: dict[str, Any]) -> None:
    realm = outcome["realm"]
    assert {c for c, owner in realm["clients"].items() if owner == "papaia-data"} == {
        "papaia-data",
        "papaia-data-ui",
    }
    assert {r for r, owner in realm["roles"].items() if owner == "papaia-data"} == ROLES
    assert "data-admin" in realm["admin_members"]
    assert not ROLES - {"data-admin"} & set(realm["admin_members"])


def test_uninstall_leaves_no_trace(outcome: dict[str, Any]) -> None:
    assert outcome["uninstall_exit"] == 0
    assert outcome["after_uninstall"] == {
        "addons": [],
        "bundle_left": False,
        "modules": [],
        "catalog": [],
    }
