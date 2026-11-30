"""Install and uninstall the add-on with the core's own commands; print the result.

Runs with the Python environment of a core checkout (its `tools` project), not
with this repository's: `tests/stack/test_core_install.py` calls it with
`uv run --project <core>/tools`. Arguments: the core checkout (a copy that
may be written to), the add-on directory and an empty work directory.

Nothing here talks to Docker or the identity service: install, the
compatibility check and uninstall work on the configuration directory, and the
realm plan is derived without a single call to the identity service.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any

NAME = "papaia-data"
DATA_HOST = "https://data.papaia.example"


def _catalog_entries(catalog: Any, config_dir: Path) -> list[dict[str, Any]]:
    """The entries of the rendered platform catalog that the add-on provides."""
    path = catalog.platform_dir(config_dir, create=False) / "services.json"
    if not path.is_file():
        return []
    services = json.loads(path.read_text(encoding="utf-8")).get("services") or []
    return [
        {
            "id": entry.get("id"),
            "kind": entry.get("kind"),
            "state": entry.get("state"),
            "public_urls": [item.get("public_url") for item in entry.get("ui") or []],
        }
        for entry in services
        if entry.get("provider") == NAME
    ]


def main(core: Path, addon: Path, work: Path) -> dict[str, Any]:
    sys.path.insert(0, str(core / "tools"))
    from lib import catalog, cli_addon, common, deployment, envtree, realm_sync

    config_dir = work / "config"
    envtree.init(config_dir, core, env_name="papaia")
    # The operator names the public address of every interface host in the root
    # .env (`<HOST_KEY>_HOST`); the catalog refuses an add-on without it.
    with (config_dir / ".env").open("a", encoding="utf-8") as root_env:
        root_env.write(f"DATA_HOST={DATA_HOST}\n")
    args = argparse.Namespace(
        config_dir=str(config_dir),
        repo_root=str(core),
        name=NAME,
        path=str(addon),
        version=None,
        force=False,
        node=None,
    )
    result: dict[str, Any] = {}

    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result["install_exit"] = cli_addon.cmd_addon_install(args)
    deployed = deployment.load(config_dir) or {}
    result["installed"] = [
        {"name": a.get("name"), "active": a.get("active")} for a in deployed.get("addons") or []
    ]
    bundle_env = config_dir / "addons" / NAME / ".env"
    env = common.parse_env_file(bundle_env) if bundle_env.is_file() else {}
    result["env_keys"] = sorted(env)
    result["generated_password"] = bool(env.get("DATA_DB_PASSWORD")) and not env[
        "DATA_DB_PASSWORD"
    ].startswith(("GENERATE_", "CHANGE_ME"))
    result["addon_dir_untouched"] = not (addon / ".env").exists()
    result["catalog"] = _catalog_entries(catalog, config_dir)

    check = argparse.Namespace(
        config_dir=str(config_dir),
        repo_root=str(core),
        target_core=None,
        target_version=None,
        target_addon_api=None,
        target_min_addon_api=None,
        json=True,
        force=False,
    )
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result["check_exit"] = cli_addon.cmd_addon_check(check)
    result["check"] = json.loads(output.getvalue() or "null")

    plan = realm_sync.build_plan(
        realm_sync.load_register(), realm_sync.load_modules(config_dir, core), []
    )
    result["realm"] = {
        "clients": {cid: spec.owner for cid, spec in plan.clients.items()},
        "roles": {name: owner for name, owner in plan.roles.items()},
        "admin_members": sorted(plan.admin_members),
    }

    with contextlib.redirect_stdout(io.StringIO()):
        result["uninstall_exit"] = cli_addon.cmd_addon_uninstall(args)
    deployed = deployment.load(config_dir) or {}
    result["after_uninstall"] = {
        "addons": [a.get("name") for a in deployed.get("addons") or []],
        "bundle_left": (config_dir / "addons" / NAME).exists(),
        "modules": [m.name for m in realm_sync.load_modules(config_dir, core)],
        "catalog": _catalog_entries(catalog, config_dir),
    }
    return result


if __name__ == "__main__":
    core_dir, addon_dir, work_dir = (Path(p) for p in sys.argv[1:4])
    print(json.dumps(main(core_dir, addon_dir, work_dir)))
