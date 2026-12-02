"""Run the add-on's compose file with the built image (DAT-29-A1 groundwork).

Builds the image of the service `data`, starts `data` and `data-db` from
deploy/papaia-addon/docker-compose.yml under its own compose project, checks the
health fields against the kit's schema, the networks and that no port is
published, and removes everything again (`down -v`). Run with `make test-live`;
`DATA_LIVE_PROJECT` and `DATA_LIVE_SUBNET` choose the project name and the
address range of its two networks. The configuration directory and the backup
target are made here the way the core makes them: the installation key, the
allow list, the catalog folder, the folder of the public key sets, the
add-on's `.env` with the model key (mode 0600) and the erasure journal
`papaia-data.jsonl` (mode 0600), which an override binds into `data` as the
core's does; `data` runs as the account that owns them.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from papaia_kit._resources import schemas_dir

pytestmark = pytest.mark.live

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / "deploy" / "papaia-addon"
CONTAINERFILE = ROOT / "deploy" / "images" / "data" / "Containerfile"
PROJECT = os.environ.get("DATA_LIVE_PROJECT", "itk-data-002")
SUBNET = os.environ.get("DATA_LIVE_SUBNET", "10.210.201.0/24")
IMAGE = f"{PROJECT}/papaia-data:test"
HEALTHZ_SCHEMA = json.loads((schemas_dir() / "healthz.v1.schema.json").read_text(encoding="utf-8"))

# Reads one health path inside the container: there is no published port.
FETCH = (
    "import sys, urllib.request, urllib.error\n"
    "try:\n"
    "    r = urllib.request.urlopen('http://127.0.0.1:8080' + sys.argv[1], timeout=5)\n"
    "    print(r.status, r.read().decode())\n"
    "except urllib.error.HTTPError as e:\n"
    "    print(e.code, e.read().decode())\n"
)


def _halves(subnet: str) -> tuple[str, str]:
    base, bits = subnet.split("/")
    prefix = ".".join(base.split(".")[:3])
    assert bits == "24", "DATA_LIVE_SUBNET must be a /24"
    return f"{prefix}.0/25", f"{prefix}.128/25"


class Stack:
    def __init__(self, workdir: Path) -> None:
        config = workdir / "config"
        (config / "certs").mkdir(parents=True)
        (config / "platform").mkdir()
        (config / "addons" / "papaia-data" / "keys").mkdir(parents=True)
        (config / "security").mkdir(mode=0o700)
        key = config / "security" / "erasure-hmac"
        key.write_text(secrets.token_hex(32) + "\n", encoding="ascii")
        key.chmod(0o600)
        # As the core does before `up` (core #467): the folder of the audience
        # with an empty list.
        azp = config / "security" / "addon-azp" / "papaia-data"
        azp.mkdir(parents=True, mode=0o755)
        (azp / "azp-allowlist.json").write_text(
            json.dumps({"version": 1, "audiences": {"papaia-data": {}}}), encoding="utf-8"
        )
        # The core's audit client folder of papaia-data, left empty: no
        # certificate issued, so data-audit-init copies nothing and the rows wait.
        audit = config / "infra" / "audit" / "clients" / "papaia-data"
        audit.mkdir(parents=True, mode=0o700)
        # The core's journal of the module: one file, 0600, the account of the
        # configuration directory, bound into the writer service `data` alone.
        journal = workdir / "backup" / "erasure-journal" / "papaia-data.jsonl"
        journal.parent.mkdir(parents=True)
        journal.touch(mode=0o600)
        self.journal = journal
        # Where the core keeps the add-on's .env and its model key (mode 0600);
        # data-erasure-key copies PAPAIA_MODEL_KEY from it into data-model-key.
        self.model_key = secrets.token_hex(16)
        self.env_file = config / "addons" / "papaia-data" / ".env"
        self.env_file.touch(mode=0o600)
        self.env_file.write_text(
            "\n".join(
                [
                    f"PAPAIA_PROJECT={PROJECT}",
                    f"PAPAIA_DATA_IMAGE={IMAGE}",
                    f"PAPAIA_CONFIG_DIR={config}",
                    f"UID={os.getuid()}",
                    f"GID={os.getgid()}",
                    f"DATA_DB_PASSWORD={secrets.token_urlsafe(24)}",
                    f"DATA_DB_SERVICE_PASSWORD={secrets.token_hex(24)}",
                    # Nothing answers here: the identity service counts as unreachable.
                    "DATA_IDENTITY_URL=https://identity.invalid/realms/papaia",
                    "DATA_PUBLIC_URL=https://data.invalid",
                    f"PAPAIA_MODEL_KEY={self.model_key}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        app, db = _halves(SUBNET)
        override = {
            "networks": {
                "data-net": {"ipam": {"config": [{"subnet": app}]}},
                "data-db": {"ipam": {"config": [{"subnet": db}]}},
            },
            # As lib/erasure_journal.py of the core writes it for a writer service.
            "services": {
                "data": {
                    "tmpfs": ["/var/lib/papaia-backup/erasure-journal:size=1m,mode=1777"],
                    "volumes": [
                        {
                            "type": "bind",
                            "source": str(journal),
                            "target": "/var/lib/papaia-backup/erasure-journal/papaia-data.jsonl",
                            "read_only": False,
                            "bind": {"create_host_path": False},
                        }
                    ],
                }
            },
        }
        self.override = workdir / "subnets.yml"
        self.override.write_text(yaml.safe_dump(override), encoding="utf-8")

    def compose(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        command = [
            "docker", "compose", "--project-name", PROJECT,
            "--file", str(ADDON / "docker-compose.yml"), "--file", str(self.override),
            "--env-file", str(self.env_file), *args,
        ]  # fmt: skip
        return subprocess.run(command, capture_output=True, text=True, check=check, timeout=300)

    def get(self, path: str) -> tuple[int, Any]:
        out = self.compose("exec", "-T", "data", "python", "-c", FETCH, path).stdout.strip()
        code, _, body = out.partition(" ")
        return int(code), json.loads(body)

    def inspect(self, service: str) -> dict[str, Any]:
        cid = self.compose("ps", "--all", "--quiet", service).stdout.strip()
        found = subprocess.run(
            ["docker", "inspect", cid], capture_output=True, text=True, check=True
        ).stdout
        info: dict[str, Any] = json.loads(found)[0]
        return info


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    subprocess.run(
        ["docker", "build", "--quiet", "--file", str(CONTAINERFILE), "--tag", IMAGE, str(ROOT)],
        capture_output=True,
        text=True,
        check=True,
        timeout=900,
    )
    live = Stack(tmp_path_factory.mktemp("live"))
    try:
        live.compose("up", "--detach", "--wait", "--wait-timeout", "180")
        yield live
    finally:
        live.compose("down", "--volumes", "--remove-orphans", check=False)
        subprocess.run(["docker", "image", "rm", IMAGE], capture_output=True, check=False)


def _valid(body: object) -> None:
    errors = list(Draft202012Validator(HEALTHZ_SCHEMA).iter_errors(body))
    assert not errors, [e.message for e in errors]


def test_health_fields_follow_the_contract(stack: Stack) -> None:
    code, body = stack.get("/healthz")
    _valid(body)
    # Database up, identity service unreachable.
    assert (code, body) == (200, {"status": "degraded"})


def test_not_ready_without_identity_service(stack: Stack) -> None:
    code, body = stack.get("/readyz")
    _valid(body)
    assert (code, body) == (503, {"status": "degraded"})


def test_no_port_is_published(stack: Stack) -> None:
    for service in ("data", "data-db"):
        info = stack.inspect(service)
        assert not info["HostConfig"]["PortBindings"], service
        assert all(not bound for bound in (info["NetworkSettings"]["Ports"] or {}).values())


def test_database_is_reachable_on_the_internal_network_only(stack: Stack) -> None:
    db_net = f"{PROJECT}-papaia-data-db"
    app_net = f"{PROJECT}-papaia-data-net"
    assert set(stack.inspect("data-db")["NetworkSettings"]["Networks"]) == {db_net}
    assert set(stack.inspect("data")["NetworkSettings"]["Networks"]) == {db_net, app_net}
    found = subprocess.run(
        ["docker", "network", "inspect", db_net], capture_output=True, text=True, check=True
    ).stdout
    assert json.loads(found)[0]["Internal"] is True


def test_service_runs_unprivileged_and_read_only(stack: Stack) -> None:
    info = stack.inspect("data")
    # The account of the configuration directory, the owner of the journal file.
    assert info["Config"]["User"] == f"{os.getuid()}:{os.getgid()}"
    assert info["HostConfig"]["ReadonlyRootfs"] is True
    assert info["HostConfig"]["CapDrop"] == ["ALL"]
    assert info["State"]["Health"]["Status"] == "healthy"


def test_data_writes_the_journal_the_core_binds_and_its_own_volumes(stack: Stack) -> None:
    # The core binds one file into an empty folder; `data` runs as its owner, and
    # data-erasure-key handed the volumes the image made for 10001 to that account.
    probe = (
        "import os\n"
        "d = '/var/lib/papaia-backup/erasure-journal'\n"
        "print(sorted(os.listdir(d)), os.access(d + '/papaia-data.jsonl', os.W_OK),\n"
        "      os.access('/var/lib/papaia-data/erasure', os.W_OK),\n"
        "      os.access('/var/lib/papaia-data/keys', os.W_OK),\n"
        "      os.access('/run/papaia-data/erasure/erasure-hmac', os.R_OK))\n"
    )
    out = stack.compose("exec", "-T", "data", "python", "-c", probe).stdout.strip()
    assert out == "['papaia-data.jsonl'] True True True True"
    assert stack.journal.stat().st_mode & 0o777 == 0o600


def test_the_model_key_is_a_file_of_data_and_in_no_environment(stack: Stack) -> None:
    # No Compose secret (Compose 5.6 refuses one from the environment for a
    # read-only service): data-erasure-key wrote the key, mode 0400, for the
    # account `data` runs as (ADR 0027).
    probe = (
        "import os\n"
        "p = '/run/secrets/data-model.key'\n"
        "s = os.stat(p)\n"
        "print(oct(s.st_mode & 0o777), s.st_uid == os.getuid(), open(p).read())\n"
    )
    out = stack.compose("exec", "-T", "data", "python", "-c", probe).stdout.strip()
    assert out == f"0o400 True {stack.model_key}"
    for service in ("data", "data-erasure-key"):
        info = stack.inspect(service)
        assert not any(stack.model_key in entry for entry in info["Config"]["Env"]), service
    assert stack.inspect("data-erasure-key")["State"]["ExitCode"] == 0


def test_data_starts_without_the_audit_certificate(stack: Stack) -> None:
    # Data #5: data-audit-init found the core's folder empty, copied nothing and
    # exited 0; `data` runs and its audit rows wait in the outbox.
    assert stack.inspect("data-audit-init")["State"]["ExitCode"] == 0
    assert stack.inspect("data")["State"]["Health"]["Status"] == "healthy"


def test_health_is_down_without_database(stack: Stack) -> None:
    stack.compose("stop", "data-db")
    deadline = time.monotonic() + 30
    while True:
        code, body = stack.get("/healthz")
        if body == {"status": "down"} or time.monotonic() > deadline:
            break
        time.sleep(1)
    _valid(body)
    assert (code, body) == (503, {"status": "down"})
