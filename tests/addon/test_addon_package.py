"""Static checks of the add-on package under deploy/papaia-addon/ (DAT-29, PLT-31).

The package is what the core installs: the manifest with `exposes:` (contract
generation 12; volume declarations of generation 13 and the restore action of
generation 14), the compose file with the two services `data` and `data-db`
and the one-shot copy of the erasure key, and the `.env.example` the core
seeds the add-on's configuration from.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from papaia_kit._resources import schemas_dir
from papaia_kit.authz import CHAIN_HOLDERS
from papaia_kit.names import entries

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "deploy" / "papaia-addon"
MANIFEST = ADDON / "papaia-app.yaml"
COMPOSE = ADDON / "docker-compose.yml"
ENV_EXAMPLE = ADDON / ".env.example"

DATA_ROLES = ["data-member", "data-author", "data-reviewer", "data-admin"]
APP_NETWORK = "${PAPAIA_PROJECT:-papaia}-papaia-data-net"
DB_NETWORK = "${PAPAIA_PROJECT:-papaia}-papaia-data-db"
INGRESS_FIELDS = {"host_key", "service", "port", "websocket", "max_body"}
# The network Studio offers other modules (its entry `studio.api`), joined while
# Studio is installed and running.
STUDIO_JOIN = {
    "addon": "papaia-studio",
    "services": ["data"],
    "network": "${PAPAIA_PROJECT:-papaia}-papaia-studio-modules",
    "optional": True,
}
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
VARIABLE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?:[:?-][^}]*)?\}")


def _yaml(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), f"{path} is not a mapping"
    return loaded


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    return _yaml(MANIFEST)


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    return _yaml(COMPOSE)


def _env_example() -> dict[str, str]:
    values = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


# -- manifest ----------------------------------------------------------------


def test_manifest_names_the_module(manifest: dict[str, Any]) -> None:
    assert manifest["name"] == "papaia-data"
    assert manifest["addon_repo"] == "papaia-data"
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"])


def test_manifest_is_built_against_generation_22(manifest: dict[str, Any]) -> None:
    # 22: the optional join of Studio's network; it covers 20, with which the core
    # issues the audit client certificate and writes the allow list of the
    # audience before `up`. A core that serves less refuses the bundle. The
    # exposes entries stay on 12.
    assert manifest["requires"] == {"addon_api": [22]}
    # 1.13.0 is the first core that serves generation 22.
    assert manifest["papaia_compat"] == ">=1.13.0"
    for entry in manifest["exposes"]:
        assert entry["requires"]["addon_api"] == [12]


def test_exposes_validates_against_the_kit_schema(manifest: dict[str, Any]) -> None:
    schema = json.loads((schemas_dir() / "exposes.v1.schema.json").read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(schema).iter_errors(manifest["exposes"]), key=str)
    assert not errors, "\n".join(e.message for e in errors)


def test_kit_manifest_conformance_passes() -> None:
    kit = Path(sys.executable).with_name("papaia-kit")
    result = subprocess.run(
        [str(kit), "conformance", "manifest", str(MANIFEST), "--compose", str(COMPOSE)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _console(manifest: dict[str, Any]) -> dict[str, Any]:
    (entry,) = [e for e in manifest["exposes"] if e["id"] == "data.console"]
    return dict(entry)


def test_exposes_names_the_console_the_metrics_entry_and_the_me_api(
    manifest: dict[str, Any],
) -> None:
    # data.me is the module API for the personal area.
    assert [(e["id"], e["kind"]) for e in manifest["exposes"]] == [
        ("data.console", "ui"),
        ("data.metrics", "rest"),
        ("data.me", "me"),
    ]
    # Roles and volumes are declared once, at the console entry.
    (metrics,) = [e for e in manifest["exposes"] if e["id"] == "data.metrics"]
    assert "roles" not in metrics
    assert "volumes" not in metrics


def test_console_entry_lists_data_for_its_four_roles(manifest: dict[str, Any]) -> None:
    entry = _console(manifest)
    assert entry["kind"] == "ui"
    assert entry["identity"] == ["person"]
    assert [role["name"] for role in entry["roles"]] == DATA_ROLES
    (surface,) = entry["ui"]
    assert surface["host_key"] == "data"
    assert surface["path"] == "/"
    assert surface["visible_for_roles"] == DATA_ROLES


def test_backup_items_are_exactly_the_compose_volumes(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    entry = _console(manifest)
    assert [(v["name"], v["backup"]) for v in entry["volumes"]] == [
        ("data-db", "include"),
        ("data-keys", "include"),
        ("papaia-erasure", "exclude"),
        ("data-erasure-key", "exclude"),
        ("data-model-key", "exclude"),
        ("data-audit-client", "exclude"),
    ]
    # What `papaia-ctl backup` archives (generation 13): every compose volume,
    # the erasure journal's local copy and the key copies never (BE-14, BE-16).
    declared = {v["name"]: v["backup"] for v in manifest["volumes"]}
    assert declared == {
        "data-db": "include",
        "data-keys": "include",
        "papaia-erasure": "exclude",
        "data-erasure-key": "exclude",
        "data-model-key": "exclude",
        "data-audit-client": "exclude",
    }
    assert all(0 < len(v["reason"]) <= 200 for v in manifest["volumes"])
    assert set(compose["volumes"]) == set(declared)
    # Besides the database no volume holds content (DAT-07-A3): the keys, the
    # journal's references and the copy of the installation key.


def test_restore_runs_the_erasure_replay_of_the_service(manifest: dict[str, Any]) -> None:
    # papaia-ctl restore and rollback run it with the database up, before
    # `data` starts (CORE-034); the image's command takes the action's name.
    assert manifest["actions"] == {
        "erasure-replay": {
            "service": "data",
            "args": ["python", "-m", "papaia_data", "erasure-replay"],
        }
    }


def test_the_replay_service_says_that_it_applies_its_local_copy(
    compose: dict[str, Any], manifest: dict[str, Any]
) -> None:
    # Core 1.14.0: with this label the core passes PAPAIA_ERASURE_TARGET=none on an
    # installation without a journal at a backup target and reads the reported row.
    service = manifest["actions"]["erasure-replay"]["service"]
    assert compose["services"][service]["labels"] == {"de.fidonis.erasure.local-copy": "1"}


def test_data_writes_the_erasure_journal_the_core_binds_in(
    compose: dict[str, Any], manifest: dict[str, Any]
) -> None:
    data = compose["services"]["data"]
    env = data["environment"]
    assert env["DATA_ERASURE_KEY_FILE"] == "/run/papaia-data/erasure/erasure-hmac"
    # The core binds papaia-data.jsonl into this folder (contract generation 14).
    assert env["DATA_ERASURE_TARGET_DIR"] == "/var/lib/papaia-backup/erasure-journal"
    assert env["DATA_ERASURE_LOCAL_DIR"] == "/var/lib/papaia-data/erasure"
    mounts = {m["target"]: m for m in data["volumes"]}
    assert "/var/lib/papaia-backup/erasure-journal" not in mounts
    assert mounts["/var/lib/papaia-data/erasure"]["source"] == "papaia-erasure"
    # `data` is a writer service of the core: the service of `erasure-replay`
    # and of the `exposes` entry of kind `me`; it runs as the journal's owner.
    assert manifest["actions"]["erasure-replay"]["service"] == "data"
    [me] = [entry for entry in manifest["exposes"] if entry["kind"] == "me"]
    assert me["address"]["service"] == "data"
    assert data["user"] == "${UID:-1000}:${GID:-1000}"
    key = mounts["/run/papaia-data/erasure"]
    assert (key["source"], key["read_only"]) == ("data-erasure-key", True)
    assert data["depends_on"]["data-erasure-key"] == {"condition": "service_completed_successfully"}


def test_the_erasure_key_is_copied_once_with_two_capabilities(compose: dict[str, Any]) -> None:
    copy = compose["services"]["data-erasure-key"]
    assert copy["restart"] == "no"
    assert copy["user"] == "0:0"
    assert copy["network_mode"] == "none"
    assert copy["read_only"] is True
    assert copy["cap_drop"] == ["ALL"]
    assert copy["cap_add"] == ["CHOWN", "DAC_READ_SEARCH"]
    assert "no-new-privileges:true" in copy["security_opt"]
    assert copy["image"] == compose["services"]["data"]["image"]
    sources = {m["source"]: m for m in copy["volumes"]}
    core_key = sources["${PAPAIA_CONFIG_DIR:?set in .env}/security/erasure-hmac"]
    assert core_key["read_only"] is True
    assert core_key["bind"] == {"create_host_path": False}
    addon_env = sources["${PAPAIA_CONFIG_DIR:?set in .env}/addons/papaia-data/.env"]
    assert addon_env["target"] == "/run/core/addon.env"
    assert addon_env["read_only"] is True
    assert addon_env["bind"] == {"create_host_path": False}
    assert sources["data-model-key"]["target"] == "/run/papaia-data/model"
    assert set(sources) == {
        "${PAPAIA_CONFIG_DIR:?set in .env}/security/erasure-hmac",
        "${PAPAIA_CONFIG_DIR:?set in .env}/addons/papaia-data/.env",
        "data-erasure-key",
        "data-model-key",
        "data-keys",
        "papaia-erasure",
    }
    assert "environment" not in copy
    # The key copy and the volumes `data` writes go to the account `data` runs as.
    script = copy["entrypoint"][-1]
    assert "owner=${UID:-1000}:${GID:-1000};" in script
    assert 'chown "$$owner" "$$dst.new";' in script
    assert script.endswith(
        'chown -R "$$owner" /var/lib/papaia-data/keys /var/lib/papaia-data/erasure'
    )


def test_no_mount_of_the_local_copy_takes_the_image_s_folder(compose: dict[str, Any]) -> None:
    # The image creates /var/lib/papaia-data/erasure as 10001:10001 0700. Docker gives
    # an empty volume the owner and mode of that folder whenever it creates a container
    # on it, which undoes the owner data-erasure-key sets before the restore action
    # (`compose run`) and leaves `data` unable to create its lock file there.
    mounts = [
        (name, mount)
        for name, service in compose["services"].items()
        for mount in service.get("volumes", [])
        if isinstance(mount, dict) and mount.get("source") == "papaia-erasure"
    ]
    assert {name for name, _ in mounts} == {"data", "data-erasure-key"}
    assert all(mount.get("volume") == {"nocopy": True} for _, mount in mounts), mounts


AUDIT_CLIENTS = "${PAPAIA_CONFIG_DIR:?set in .env}/infra/audit/clients/papaia-data"
AUDIT_COPY = "data-audit-client"


def test_the_audit_certificate_reaches_data_by_a_step_of_its_own(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    """Data #5: papaia-audit takes only certificates of its own ingest CA, never
    one of the platform PKI; `data` delivers with the certificate the core
    issues for papaia-data, which data-audit-init copies for it (ADR 0024)."""
    services = compose["services"]
    step, data = services["data-audit-init"], services["data"]
    assert step["user"] == "0:0"
    assert step["network_mode"] == "none"
    assert step["restart"] == "no"
    assert step["read_only"] is True
    assert step["cap_drop"] == ["ALL"]
    # Read the key whoever owns it, hand the copy over; never DAC_READ_SEARCH.
    assert step["cap_add"] == ["CHOWN", "DAC_OVERRIDE"]
    assert "no-new-privileges:true" in step["security_opt"]
    assert step["image"] == data["image"]
    assert "environment" not in step
    mounts = {m["target"]: m for m in step["volumes"]}
    # The folder of this source only, read-only, created when missing so that an
    # installation without the certificate starts; never the folder of every source.
    source = mounts["/audit-client"]
    assert (source["type"], source["source"]) == ("bind", AUDIT_CLIENTS)
    assert source["read_only"] is True
    assert source["bind"] == {"create_host_path": True}
    script = mounts["/etc/papaia-data/audit"]
    assert (script["source"], script["read_only"]) == ("./integration/data-audit", True)
    assert (ADDON / "integration" / "data-audit" / "copy-client.sh").is_file()
    copy = mounts["/audit-copy"]
    assert (copy["type"], copy["source"]) == ("volume", AUDIT_COPY)
    assert copy.get("read_only") is not True
    assert len(mounts) == 3
    assert step["entrypoint"] == ["/bin/sh", "/etc/papaia-data/audit/copy-client.sh"]
    origin, target, owner = step["command"]
    assert (origin, target) == ("/audit-client", "/audit-copy/client")
    # The copy belongs to the account `data` runs as.
    assert owner == data["user"] == "${UID:-1000}:${GID:-1000}"
    (seen,) = [m for m in data["volumes"] if m["source"] == AUDIT_COPY]
    assert (seen["type"], seen["read_only"]) == ("volume", True)
    folder = data["environment"]["DATA_AUDIT_CLIENT_DIR"]
    assert folder == seen["target"] + target.removeprefix("/audit-copy")
    # The default ingest address, https on data-net: no override in the bundle.
    assert "DATA_AUDIT_URL" not in data["environment"]
    assert data["depends_on"]["data-audit-init"] == {"condition": "service_completed_successfully"}
    # No other service sees the copy or any folder of the core's audit store.
    for name, service in services.items():
        for m in service.get("volumes") or []:
            mount_source = str(m["source"] if isinstance(m, dict) else m.split(":", 1)[0])
            if mount_source == AUDIT_COPY:
                assert name in ("data-audit-init", "data"), name
            if "infra/audit" in mount_source:
                assert (name, mount_source) == ("data-audit-init", AUDIT_CLIENTS)
    # `data` reaches papaia-audit on the add-on network the core attaches it to.
    assert "papaia-audit" in manifest["networks"]["attach"]
    assert "data-net" in data["networks"]
    assert compose["networks"]["data-net"]["name"] == manifest["networks"]["app_network"]


def test_no_service_mounts_the_backup_target(compose: dict[str, Any]) -> None:
    """The core's gate refuses any mount of PAPAIA_BACKUP_DIR or of erasure-journal."""
    for name, service in compose["services"].items():
        for volume in service.get("volumes") or []:
            source = volume.get("source", "") if isinstance(volume, dict) else volume
            assert "PAPAIA_BACKUP_DIR" not in source, name
            assert "erasure-journal" not in Path(str(source).split(":", 1)[0]).parts, name
    for name, volume in (compose.get("volumes") or {}).items():
        device = ((volume or {}).get("driver_opts") or {}).get("device", "")
        assert "PAPAIA_BACKUP_DIR" not in device and "erasure-journal" not in device, name


def test_ingress_entry_points_at_the_service(manifest: dict[str, Any]) -> None:
    ingress = manifest["integration"]["nginx"]
    assert ingress == [{"host_key": "data", "service": "data", "port": 8080}]
    for entry in ingress:
        assert set(entry) <= INGRESS_FIELDS


def test_attached_core_services_are_proxy_identity_model_gateway_and_audit_store_only(
    manifest: dict[str, Any],
) -> None:
    assert manifest["networks"] == {
        "app_network": APP_NETWORK,
        "attach": ["nginx-proxy-manager", "keycloak", "litellm", "papaia-audit"],
        "join_addons": [STUDIO_JOIN],
    }


def test_data_joins_the_network_studio_offers_only_while_studio_is_there(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    (join,) = manifest["networks"]["join_addons"]
    # Optional: Studio is no requirement, and without it nothing is joined and
    # nothing warned. Never Studio's app network, which carries every route.
    assert join["optional"] is True
    assert "addons" not in manifest["requires"]
    assert join["network"].endswith("-papaia-studio-modules")
    # Only `data`; the database and the one-shots stay where they are.
    assert join["services"] == ["data"]
    assert "data" in compose["services"]
    # The core adds the network itself; the compose file does not declare it.
    assert set(compose["networks"]) == {"data-net", "data-db"}


def test_data_reaches_the_model_gateway_with_its_key_as_a_file(compose: dict[str, Any]) -> None:
    # The core writes the module key as PAPAIA_MODEL_KEY into the add-on's .env
    # (architecture M-02); `data` reads it from a file, never from its
    # environment. No Compose secret: Compose 5.6 refuses one from an
    # environment variable for a read-only service (ADR 0027).
    data = compose["services"]["data"]
    env = data["environment"]
    assert env["DATA_MODEL_URL"] == "${DATA_MODEL_URL-http://litellm:4000/v1}"
    assert env["DATA_MODEL_KEY_FILE"] == "/run/secrets/data-model.key"
    assert not any("PAPAIA_MODEL_KEY" in str(value) for value in env.values())
    assert data["read_only"] is True
    assert "secrets" not in data
    assert "secrets" not in compose
    mounts = {m["target"]: m for m in data["volumes"]}
    key = mounts["/run/secrets"]
    assert (key["type"], key["source"], key["read_only"]) == ("volume", "data-model-key", True)
    assert data["depends_on"]["data-erasure-key"] == {"condition": "service_completed_successfully"}
    # The one-shot writes the key with mode 0400 for the account of `data`.
    script = compose["services"]["data-erasure-key"]["entrypoint"][-1]
    assert "key=/run/papaia-data/model/data-model.key;" in script
    assert "(umask 0377;" in script
    assert 'chown "$$owner" "$$key.new";' in script
    assert 'mv -f "$$key.new" "$$key";' in script
    assert _env_example()["DATA_MODEL_URL"] == "http://litellm:4000/v1"
    assert "PAPAIA_MODEL_KEY" not in _env_example()


def test_data_reaches_the_identity_service_over_the_attached_network(
    compose: dict[str, Any],
) -> None:
    # The issuer (DATA_IDENTITY_URL) is the browser-facing address, which a
    # container does not necessarily resolve. The discovery document is fetched
    # from the bundled identity service on `data-net`, which `keycloak` joins
    # (networks.attach); no extra host entry is needed.
    data = compose["services"]["data"]
    assert data["environment"]["DATA_IDENTITY_INTERNAL_URL"] == "${DATA_IDENTITY_INTERNAL_URL:-}"
    assert "extra_hosts" not in data
    assert "data-net" in data["networks"]
    assert _env_example()["DATA_IDENTITY_INTERNAL_URL"] == "https://keycloak:8443/realms/papaia"


def test_components_name_the_images_of_the_compose_file(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    variables = {c["id"]: c["image_var"] for c in manifest["components"]}
    assert variables == {"papaia-data": "PAPAIA_DATA_IMAGE", "postgres": "PAPAIA_DATA_DB_IMAGE"}
    images = {name: service["image"] for name, service in compose["services"].items()}
    assert images["data"].startswith("${PAPAIA_DATA_IMAGE:-")
    assert images["data-db"].startswith("${PAPAIA_DATA_DB_IMAGE:-")
    for component in manifest["components"]:
        image = images["data" if component["id"] == "papaia-data" else "data-db"]
        default = image.split(":-", 1)[1].rstrip("}")
        tag = default.split("@", 1)[0].rsplit(":", 1)[1]
        assert tag == component["version"], (component["id"], tag)


# -- compose -----------------------------------------------------------------


def test_two_services_and_the_two_copies(compose: dict[str, Any]) -> None:
    assert set(compose["services"]) == {"data", "data-db", "data-erasure-key", "data-audit-init"}


def test_no_service_publishes_a_host_port(compose: dict[str, Any]) -> None:
    for name, service in compose["services"].items():
        assert "ports" not in service, name
        # The key copy has no network at all.
        assert service.get("network_mode") in (None, "none"), name


def test_database_sits_on_an_internal_network_only(compose: dict[str, Any]) -> None:
    networks = compose["networks"]
    assert set(networks) == {"data-net", "data-db"}
    assert networks["data-net"]["name"] == APP_NETWORK
    assert networks["data-db"]["name"] == DB_NETWORK
    assert networks["data-db"]["internal"] is True
    assert networks["data-net"].get("internal") is not True
    services = compose["services"]
    assert services["data-db"]["networks"] == ["data-db"]
    assert sorted(services["data"]["networks"]) == ["data-db", "data-net"]


def test_data_runs_hardened(compose: dict[str, Any]) -> None:
    data = compose["services"]["data"]
    assert data["user"] == "${UID:-1000}:${GID:-1000}"
    assert data["read_only"] is True
    assert data["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in data["security_opt"]
    assert any(str(t).startswith("/tmp:") for t in data["tmpfs"])
    assert data["mem_limit"]
    assert data["cpus"]
    assert data["pids_limit"]
    assert data["healthcheck"]["test"][:3] == ["CMD", "python", "-m"]
    assert "papaia_data.probe" in data["healthcheck"]["test"]


def test_data_mounts_certificates_its_key_volume_and_the_public_key_folder(
    compose: dict[str, Any],
) -> None:
    mounts = {m["target"]: m for m in compose["services"]["data"]["volumes"]}
    assert set(mounts) == {
        "/certs",
        "/var/lib/papaia-data/keys",
        "/run/papaia-data/client-keys",
        "/run/papaia/security/azp",
        "/run/papaia/platform",
        # Erasure journal: local copy and key copy; the core binds the journal.
        "/var/lib/papaia-data/erasure",
        "/run/papaia-data/erasure",
        # The copy of the model key (ADR 0027).
        "/run/secrets",
        # The copy of the audit client certificate (ADR 0024).
        "/run/papaia-data/audit",
    }
    certs = mounts["/certs"]
    assert (certs["type"], certs["read_only"]) == ("bind", True)
    keys = mounts["/var/lib/papaia-data/keys"]
    assert (keys["type"], keys["source"]) == ("volume", "data-keys")
    public = mounts["/run/papaia-data/client-keys"]
    assert public["type"] == "bind"
    assert public["source"] == "${PAPAIA_CONFIG_DIR:?set in .env}/addons/papaia-data/keys"


def test_data_reads_the_allow_list_of_its_audience_read_only(compose: dict[str, Any]) -> None:
    # The realm sync writes one list per audience of an add-on,
    # security/addon-azp/<audience>/azp-allowlist.json; only the folder of
    # papaia-data is mounted, not the security folder (DAT-08, PLT-18). The
    # folder, so the core can replace the file by renaming.
    mounts = {m["target"]: m for m in compose["services"]["data"]["volumes"]}
    allowlist = mounts["/run/papaia/security/azp"]
    assert (allowlist["type"], allowlist["read_only"]) == ("bind", True)
    assert allowlist["source"] == (
        "${PAPAIA_CONFIG_DIR:?set in .env}/security/addon-azp/papaia-data"
    )
    env = compose["services"]["data"]["environment"]
    assert env["DATA_AZP_ALLOWLIST_FILE"] == "/run/papaia/security/azp/azp-allowlist.json"


def test_data_reads_the_platform_catalog_read_only(compose: dict[str, Any]) -> None:
    # Module switcher, branding and logo of the frame (PLT-25, PLT-28-A4): the
    # core renders platform/services.json; the folder is mounted, so a file
    # replaced by renaming reaches the service, and nothing is written there.
    mounts = {m["target"]: m for m in compose["services"]["data"]["volumes"]}
    platform = mounts["/run/papaia/platform"]
    assert (platform["type"], platform["read_only"]) == ("bind", True)
    assert platform["source"] == "${PAPAIA_CONFIG_DIR:?set in .env}/platform"
    env = compose["services"]["data"]["environment"]
    assert env["DATA_CATALOG_FILE"] == "/run/papaia/platform/services.json"
    # Studio's handover address comes from the same catalog (DAT-18-A5); the
    # handover schema is part of the image, so there is no setting for it.
    assert "DATA_HANDOVER_SCHEMA_FILE" not in env


def test_sign_in_client_key_is_declared_for_the_realm_sync(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # The core registers the public key set at papaia-data-ui (private_key_jwt);
    # the file is the one `data` writes into the mounted folder.
    assert manifest["client_keys"] == [
        {"client": "papaia-data-ui", "jwks_file": "keys/papaia-data-ui.jwks.json"},
        {"client": "papaia-data", "jwks_file": "keys/papaia-data.jwks.json"},
    ]
    env = compose["services"]["data"]["environment"]
    assert env["DATA_UI_JWKS_FILE"] == "/run/papaia-data/client-keys/papaia-data-ui.jwks.json"
    assert env["DATA_UI_KEY_FILE"] == "/var/lib/papaia-data/keys/papaia-data-ui.pem"
    assert env["DATA_PUBLIC_URL"] == "${DATA_PUBLIC_URL:?set in .env}"
    assert manifest["env_prompts"]["DATA_PUBLIC_URL"]["default_from_core"] == "DATA_HOST"


def test_every_sign_in_client_declares_its_addresses(manifest: dict[str, Any]) -> None:
    # The core registers exactly the declared paths at a client (contract
    # generation 18); a client without an entry gets no address, and every
    # sign-in ends with `invalid_redirect_uri` (#11). The clients come from the
    # register of the kit, so a new sign-in client needs an entry as well.
    owned = {e.name for e in entries("client") if e.owner == "papaia-data"}
    sign_in = owned - CHAIN_HOLDERS
    assert sign_in == {"papaia-data-ui"}
    declared = {entry["client"]: entry for entry in manifest["client_addresses"]}
    assert set(declared) == sign_in
    assert len(declared) == len(manifest["client_addresses"])
    hosts = {entry["host_key"] for entry in manifest["integration"]["nginx"]}
    assert {entry["host_key"] for entry in declared.values()} <= hosts
    # The paths the service signs in and out with: `Settings.redirect_uri` and
    # the address after the sign-out in `papaia_data.__main__`.
    assert declared["papaia-data-ui"] == {
        "client": "papaia-data-ui",
        "host_key": "data",
        "redirects": ["/auth/callback"],
        "post_logout": ["/"],
    }
    source = ROOT / "apps" / "data" / "src" / "papaia_data"
    config = (source / "config.py").read_text(encoding="utf-8")
    assert 'return f"{self.public_url}/auth/callback"' in config
    main = (source / "__main__.py").read_text(encoding="utf-8")
    assert 'post_logout_uri=f"{settings.public_url}/"' in main


def test_chain_holder_key_and_the_catalog_are_wired(compose: dict[str, Any]) -> None:
    # The chain holder papaia-data authenticates with its own key
    # (private_key_jwt) from the same key volume; the platform catalog is the
    # only way Data learns about sources (DAT-09). Its folder is mounted
    # read-only, since the core replaces services.json by renaming.
    env = compose["services"]["data"]["environment"]
    assert env["DATA_CHAIN_KEY_FILE"] == "/var/lib/papaia-data/keys/papaia-data.pem"
    assert env["DATA_CHAIN_JWKS_FILE"] == "/run/papaia-data/client-keys/papaia-data.jwks.json"
    assert env["DATA_CATALOG_FILE"] == "/run/papaia/platform/services.json"
    mounts = {m["target"]: m for m in compose["services"]["data"]["volumes"]}
    catalog = mounts["/run/papaia/platform"]
    assert (catalog["type"], catalog["read_only"]) == ("bind", True)
    assert catalog["source"] == "${PAPAIA_CONFIG_DIR:?set in .env}/platform"


def test_person_limits_default_to_the_annex_values(compose: dict[str, Any]) -> None:
    # d&a 1.7: two calls at the same time and 60 per minute per person; the
    # operator may tighten them in .env, the service refuses anything wider.
    env = compose["services"]["data"]["environment"]
    assert env["DATA_LIMIT_PERSON_CONCURRENT"] == "${DATA_LIMIT_PERSON_CONCURRENT:-2}"
    assert env["DATA_LIMIT_PERSON_PER_MINUTE"] == "${DATA_LIMIT_PERSON_PER_MINUTE:-60}"


def test_database_image_is_postgresql_16_pinned_by_digest(compose: dict[str, Any]) -> None:
    image = compose["services"]["data-db"]["image"]
    default = image.split(":-", 1)[1].rstrip("}")
    assert default.startswith("docker.io/library/postgres:16.")
    assert DIGEST.search(default)
    db = compose["services"]["data-db"]
    assert db["volumes"] == ["data-db:/var/lib/postgresql/data"]
    assert "no-new-privileges:true" in db["security_opt"]


def test_every_compose_variable_is_documented() -> None:
    documented = _env_example()
    used = set(VARIABLE.findall(COMPOSE.read_text(encoding="utf-8")))
    # Resolved by the core from its own .env, never set per add-on: the project
    # name and the account of the configuration directory (UID, GID).
    used -= {"PAPAIA_PROJECT", "UID", "GID"}
    missing = sorted(used - set(documented))
    assert not missing, f"undocumented in .env.example: {missing}"


def test_env_example_holds_placeholders_only() -> None:
    for key, value in _env_example().items():
        if re.search(r"PASSWORD|SECRET|TOKEN|KEY", key):
            assert value.startswith("GENERATE_") or value == "CHANGE_ME", key


def test_env_prompts_cover_every_variable_without_a_literal_default(
    manifest: dict[str, Any],
) -> None:
    prompts = manifest["env_prompts"]
    for key, value in _env_example().items():
        if value == "CHANGE_ME":
            assert key in prompts, key
    assert prompts["DATA_DB_PASSWORD"]["secret"] is True
    assert prompts["DATA_DB_SERVICE_PASSWORD"]["secret"] is True
    assert prompts["DATA_IDENTITY_URL"]["default_from_core"] == "OIDC_ISSUER"
    assert prompts["PAPAIA_CONFIG_DIR"]["default_from_core"] == "PAPAIA_CONFIG_DIR"
    # The backup target is the core's to bind (contract generation 14).
    assert "PAPAIA_BACKUP_DIR" not in prompts


def test_data_works_as_its_own_database_role(compose: dict[str, Any]) -> None:
    """The owner applies migrations; the work runs as data_service (DAT-25-A3)."""
    data = compose["services"]["data"]["environment"]
    database = compose["services"]["data-db"]["environment"]
    assert data["DATA_DB_SERVICE_PASSWORD"] == "${DATA_DB_SERVICE_PASSWORD:?set in .env}"
    assert "DATA_DB_SERVICE_PASSWORD" not in str(database)
    assert _env_example()["DATA_DB_SERVICE_PASSWORD"] == "GENERATE_SECRET"
