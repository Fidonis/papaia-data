"""Image rules of the add-on and the release build (DAT-30, PLT-36, PLT-37).

Every image of the delivery is named with a fixed version tag and its digest,
runs without root, read only and without capabilities, and the image built
here comes from pinned bases for both platforms, is listed (CycloneDX),
scanned, signed and verified. The cases below feed the rule check with broken
deliveries; the last blocks hold the tree, the Makefile and the workflow to
the rules. The signed round trip on a throwaway registry is
tests/stack/test_image_release_live.py (make test-images).
"""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path
from typing import Any

import pytest
import yaml

import release_images as ri

ROOT = Path(__file__).resolve().parents[2]
DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
OWN = "ghcr.io/fidonis/papaia-data"
DB = "docker.io/library/postgres"
COMPOSE_REL = "deploy/papaia-addon/docker-compose.yml"
CONTAINERFILE = "deploy/images/data/Containerfile"
INPUTS = ("pyproject.toml", "uv.lock", "apps/data/pyproject.toml", "apps/data/src")
WORKFLOW = ROOT / ".github" / "workflows" / "images.yml"
DOCS = ROOT / "docs" / "images.md"
ACTION_SHA = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")
DB_CAPABILITIES = ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID")


def _config(*deviations: tuple[str, ...]) -> ri.Config:
    """Deviations as (service, rule) or (service, "capabilities", name, ...)."""
    return ri.Config(
        platforms=("linux/amd64", "linux/arm64"),
        images=(ri.OwnImage(OWN, "PAPAIA_DATA_IMAGE", CONTAINERFILE, "service", INPUTS),),
        deviations=tuple(
            ri.Deviation(COMPOSE_REL, service, rule, "needed for the test", tuple(caps))
            for service, rule, *caps in deviations
        ),
    )


CONFIG = ri.load_config(ROOT)
IMAGE = CONFIG.images[0]


def _workflow() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _triggers(workflow: dict[str, Any]) -> set[str]:
    # YAML 1.1 reads the key `on` as the boolean True.
    on = workflow["on"] if "on" in workflow else workflow[True]  # type: ignore[index]
    return set(on)


def _runs(job: dict[str, Any]) -> str:
    return "\n".join(str(step["run"]) for step in job.get("steps", []) if "run" in step)


def _makefile() -> str:
    return (ROOT / "Makefile").read_text(encoding="utf-8")


def _recipe(target: str) -> str:
    found = re.search(rf"^{target}:.*\n((?:\t.*\n)+)", _makefile(), re.M)
    assert found is not None, target
    return found[1]


def _variable(name: str) -> str:
    found = re.search(rf"^{name} :?= ((?:.*\\\n)*.*)$", _makefile(), re.M)
    assert found is not None, name
    return found[1]


# --- image references ----------------------------------------------------------


@pytest.mark.parametrize(
    "ref",
    [
        f"{OWN}:0.1.0@{DIGEST}",
        f"{DB}:16.16@{DIGEST}",
        f"python:3.12.16-slim-trixie@{DIGEST}",
        f"127.0.0.1:62040/unpublished/papaia-data:0.1.0@{DIGEST}",
    ],
)
def test_a_version_tag_with_a_digest_is_accepted(ref: str) -> None:
    assert ri.pin_problems(ref) == []


@pytest.mark.parametrize(
    ("ref", "word"),
    [
        (f"{OWN}:0.1.0", "digest"),
        (f"{OWN}@{DIGEST}", "tag"),
        (OWN, "tag"),
        (f"{OWN}:latest@{DIGEST}", "latest"),
        (f"{OWN}:dev@{DIGEST}", "dev"),
        (f"{OWN}:0.1.0-dev@{DIGEST}", "dev"),
        (f"{OWN}:main@{DIGEST}", "branch"),
        (f"{OWN}:feat-images@{DIGEST}", "version"),
        (f"{OWN}:16@{DIGEST}", "version"),
        (f"{OWN}:0.1.0@sha256:abc", "digest"),
        (f"{OWN}:0.1.0@sha512:{'a' * 64}", "digest"),
        (f"{OWN.upper()}:0.1.0@{DIGEST}", "name"),
    ],
)
def test_other_references_are_refused(ref: str, word: str) -> None:
    problems = ri.pin_problems(ref)
    assert problems, ref
    assert word in " ".join(problems)


# --- compose file --------------------------------------------------------------

SERVICE = {
    "image": f"${{PAPAIA_DATA_IMAGE:-{OWN}:0.1.0@{DIGEST}}}",
    "user": "10001:10001",
    "read_only": True,
    "cap_drop": ["ALL"],
    "security_opt": ["no-new-privileges:true"],
}


def _delivery(
    tmp_path: Path, services: dict[str, Any], *, env: str | None = None, version: str = "0.1.0"
) -> Path:
    bundle = tmp_path / "deploy" / "papaia-addon"
    bundle.mkdir(parents=True, exist_ok=True)
    compose = bundle / "docker-compose.yml"
    compose.write_text(yaml.safe_dump({"services": services}), encoding="utf-8")
    manifest = {
        "version": version,
        "components": [
            {"id": "papaia-data", "image_var": "PAPAIA_DATA_IMAGE", "version": version},
            {"id": "postgres", "image_var": "PAPAIA_DATA_DB_IMAGE", "version": "16.16"},
        ],
    }
    (bundle / "papaia-app.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    if env is None:
        env = f"PAPAIA_DATA_IMAGE={OWN}:0.1.0@{DIGEST}\nPAPAIA_DATA_DB_IMAGE={DB}:16.16@{DIGEST}\n"
    (bundle / ".env.example").write_text(env, encoding="utf-8")
    return compose


def _problems(tmp_path: Path, services: dict[str, Any], *deviations: tuple[str, ...]) -> str:
    compose = _delivery(tmp_path, services)
    return "\n".join(ri.compose_problems(tmp_path, compose, _config(*deviations)))


def test_a_hardened_pinned_service_passes(tmp_path: Path) -> None:
    assert _problems(tmp_path, {"data": SERVICE}) == ""


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"image": f"${{PAPAIA_DATA_IMAGE:-{OWN}:0.1.0}}"}, "digest"),
        ({"image": f"${{PAPAIA_DATA_IMAGE:-{OWN}:latest@{DIGEST}}}"}, "latest"),
        ({"image": "${PAPAIA_DATA_IMAGE}"}, "default"),
        ({"image": f"${{PAPAIA_DATA_IMAGE:-{OWN}:0.3.0@{DIGEST}}}"}, "0.1.0"),
        ({"image": f"${{OTHER_IMAGE:-{OWN}:0.1.0@{DIGEST}}}"}, "PAPAIA_DATA_IMAGE"),
        ({"build": {"context": "."}}, "build"),
        ({"read_only": False}, "read_only"),
        ({"cap_drop": ["NET_RAW"]}, "cap_drop"),
        ({"security_opt": []}, "no-new-privileges"),
        ({"privileged": True}, "privileged"),
        ({"user": "0:0"}, "root"),
        ({"user": "root"}, "root"),
        ({"user": "00"}, "root"),
        ({"user": "0000:1"}, "root"),
        ({"user": 0}, "root"),
        ({"user": "+0"}, "numeric"),
        ({"user": "0x0"}, "numeric"),
        ({"user": "10001:data"}, "numeric"),
        ({"user": "data"}, "numeric"),
        ({"pid": "host"}, "host"),
        ({"ipc": "host"}, "host"),
        ({"network_mode": "host"}, "host"),
        ({"userns_mode": "host"}, "host"),
        ({"network_mode": "container:other"}, "namespace"),
        ({"network_mode": "service:data-db"}, "namespace"),
        ({"security_opt": ["no-new-privileges:true", "seccomp:unconfined"]}, "unconfined"),
        ({"security_opt": ["no-new-privileges:true", "apparmor=unconfined"]}, "unconfined"),
        ({"security_opt": ["no-new-privileges:true", "label:disable"]}, "label"),
        ({"security_opt": ["no-new-privileges:true", "no-new-privileges:false"]}, "contradicts"),
        ({"devices": ["/dev/kmsg:/dev/kmsg"]}, "devices"),
        ({"group_add": ["0"]}, "group_add"),
        ({"sysctls": {"net.ipv4.ip_forward": 1}}, "sysctls"),
        ({"volumes": ["/var/run/docker.sock:/var/run/docker.sock:ro"]}, "socket"),
        (
            {"volumes": [{"type": "bind", "source": "/run/docker.sock", "target": "/d.sock"}]},
            "socket",
        ),
        ({"volumes": ["${DATA_SOCKET:-/var/run/docker.sock}:/d.sock"]}, "socket"),
        ({"volumes": ["/:/host:ro"]}, "host directory"),
        ({"volumes": ["/var/../run:/host-run"]}, "host directory"),
        ({"volumes": ["/run/containerd:/c:ro"]}, "host directory"),
        ({"volumes": ["${DATA_HOST_DIR:-/run}:/host-run:ro"]}, "host directory"),
        ({"cap_add": ["CHOWN"]}, "capabilities"),
    ],
)
def test_a_broken_service_is_reported(tmp_path: Path, change: dict[str, Any], word: str) -> None:
    found = _problems(tmp_path, {"data": {**SERVICE, **change}})
    assert "data" in found
    assert word in found


@pytest.mark.parametrize(
    "change",
    [
        {"network_mode": "none"},
        {"volumes": ["data-db:/var/lib/postgresql/data"]},
        {"volumes": [{"type": "bind", "source": "${PAPAIA_CONFIG_DIR:?x}/certs", "target": "/c"}]},
        {"volumes": [{"type": "tmpfs", "target": "/run"}]},
        {"tmpfs": ["/var/run/postgresql:size=8m,mode=2777"]},
    ],
)
def test_settings_inside_the_confinement_pass(tmp_path: Path, change: dict[str, Any]) -> None:
    assert _problems(tmp_path, {"data": {**SERVICE, **change}}) == ""


def test_a_service_without_a_user_counts_as_root(tmp_path: Path) -> None:
    database = {**SERVICE, "image": f"${{PAPAIA_DATA_DB_IMAGE:-{DB}:16.16@{DIGEST}}}"}
    del database["user"]
    assert "root" in _problems(tmp_path, {"data-db": database})
    assert _problems(tmp_path, {"data-db": database}, ("data-db", "root")) == ""
    assert _problems(tmp_path, {"data-db": {**database, "user": "999:999"}}) == ""
    # The image built here sets its user, but the delivery names it as well.
    own = {k: v for k, v in SERVICE.items() if k != "user"}
    assert "root" in _problems(tmp_path, {"data": own})


def test_the_account_of_the_configuration_directory_is_a_listed_deviation(
    tmp_path: Path,
) -> None:
    # The writer of the erasure journal runs as the owner of the journal file.
    owner = {**SERVICE, "user": ri.OWNER_USER}
    assert "owner without a reason" in _problems(tmp_path, {"data": owner})
    assert _problems(tmp_path, {"data": owner}, ("data", "owner")) == ""
    assert "stale deviation owner" in _problems(tmp_path, {"data": SERVICE}, ("data", "owner"))
    # Only that exact form; any other variable is no numeric user.
    for user in ("${UID}:${GID}", "${PAPAIA_UID:-1000}:${GID:-1000}", "${UID:-0}:${GID:-0}"):
        assert "numeric" in _problems(tmp_path, {"data": {**SERVICE, "user": user}}), user


def test_a_component_version_must_match_the_tag(tmp_path: Path) -> None:
    database = {**SERVICE, "image": f"${{PAPAIA_DATA_DB_IMAGE:-{DB}:16.9@{DIGEST}}}"}
    assert "16.16" in _problems(tmp_path, {"data-db": database})


def test_a_capability_deviation_names_exactly_the_added_capabilities(tmp_path: Path) -> None:
    service = {**SERVICE, "cap_add": ["CHOWN", "FOWNER"]}
    listed = ("data", "capabilities", "FOWNER", "CHOWN")
    assert _problems(tmp_path, {"data": service}, listed) == ""
    more = {**service, "cap_add": ["CHOWN", "FOWNER", "SYS_ADMIN"]}
    assert "SYS_ADMIN" in _problems(tmp_path, {"data": more}, listed)
    fewer = {**service, "cap_add": ["CHOWN"]}
    assert "FOWNER" in _problems(tmp_path, {"data": fewer}, listed)


def test_a_deviation_without_a_service_is_stale(tmp_path: Path) -> None:
    found = _problems(tmp_path, {"data": SERVICE}, ("data", "capabilities", "CHOWN"))
    assert "stale" in found


def test_the_example_environment_names_the_same_pins(tmp_path: Path) -> None:
    env = f"PAPAIA_DATA_IMAGE={OWN}:0.1.0\n"
    compose = _delivery(tmp_path, {"data": SERVICE}, env=env)
    assert ".env.example" in "\n".join(ri.compose_problems(tmp_path, compose, _config()))
    empty = _delivery(tmp_path, {"data": SERVICE}, env="PAPAIA_DATA_IMAGE=\n")
    assert ".env.example" in "\n".join(ri.compose_problems(tmp_path, empty, _config()))


# --- Containerfile -------------------------------------------------------------

CONTAINER = f"""\
FROM ghcr.io/astral-sh/uv:0.11.28@{DIGEST} AS uv
FROM python:3.12.16-slim-trixie@{DIGEST} AS build
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
COPY apps/data/pyproject.toml apps/data/pyproject.toml
RUN uv pip install --require-hashes --no-deps --requirement /tmp/requirements.txt
COPY apps/data/src/papaia_data /opt/app/papaia_data
FROM python:3.12.16-slim-trixie@{DIGEST} AS service
ARG VERSION=0.0.0
LABEL org.opencontainers.image.version="${{VERSION}}"
COPY --from=build /opt/venv /opt/venv
USER 10001:10001
"""


def _containerfile(tmp_path: Path, text: str) -> str:
    path = tmp_path / CONTAINERFILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return "\n".join(ri.dockerfile_problems(tmp_path, _config().images[0]))


def test_a_pinned_containerfile_passes(tmp_path: Path) -> None:
    assert _containerfile(tmp_path, CONTAINER) == ""


@pytest.mark.parametrize(
    ("old", "new", "word"),
    [
        (f"slim-trixie@{DIGEST} AS service", "slim-trixie AS service", "digest"),
        (f"uv:0.11.28@{DIGEST}", "uv:latest", "latest"),
        (
            "COPY --from=uv",
            "COPY --from=ghcr.io/example/tools:1.0 /x /x\nCOPY --from=uv",
            "digest",
        ),
        ("COPY apps/data/src/papaia_data", "COPY . /src\nCOPY apps/data/src/papaia_data", "input"),
        (
            "COPY apps/data/src/papaia_data",
            "COPY scripts /s\nCOPY apps/data/src/papaia_data",
            "input",
        ),
        ("COPY apps/data/src/papaia_data", "ADD https://example.org/x.tar /x\nCOPY apps", "ADD"),
        ("USER 10001:10001", "USER root", "USER"),
        ("USER 10001:10001", "USER 0", "USER"),
        ("USER 10001:10001", "USER 000:10001", "USER"),
        ("USER 10001:10001", "", "USER"),
        ("AS service", "AS runtime", "service"),
        ('LABEL org.opencontainers.image.version="${VERSION}"', "", "version"),
        ("--require-hashes ", "", "hashes"),
    ],
)
def test_a_broken_containerfile_is_reported(tmp_path: Path, old: str, new: str, word: str) -> None:
    assert old in CONTAINER
    assert word in _containerfile(tmp_path, CONTAINER.replace(old, new))


# --- configuration -------------------------------------------------------------


def _tree(tmp_path: Path) -> Path:
    _delivery(tmp_path, {"data": SERVICE})
    _containerfile(tmp_path, CONTAINER)
    for name in (
        "pyproject.toml",
        "uv.lock",
        "apps/data/pyproject.toml",
        "schemas/data-handover-1.json",
    ):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    (tmp_path / "apps" / "data" / "src").mkdir(parents=True)
    (tmp_path / "vendor" / "papaia-kit").mkdir(parents=True)
    return tmp_path / ri.CONFIG_PATH


@pytest.mark.parametrize(
    ("old", "new", "word"),
    [
        ("version = 1\n", "version = 1\nextra = 1\n", "extra"),
        ('rule = "root"', 'rule = "anything"', "rule"),
        ('target = "service"', 'target = "Service stage"', "target"),
        ('"vendor/papaia-kit"]', '"vendor/papaia-kit", "../outside"]', "inside"),
        ('"vendor/papaia-kit"]', '"vendor/papaia-kit", "/etc"]', "inside"),
        ('"vendor/papaia-kit"]', '"vendor/papaia-kit", "missing"]', "inside"),
        ('"vendor/papaia-kit"]', '"vendor/papaia-kit", "uv.lock"]', "inputs"),
        (
            'capabilities = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"]\n',
            "",
            "list each",
        ),
        ('"SETGID", "SETUID"]', '"SETGID", "setuid"]', "capabilities"),
        ('"SETGID", "SETUID"]', '"SETGID", "SETGID"]', "capabilities"),
        (
            'rule = "root"\nreason',
            'rule = "root"\ncapabilities = ["CHOWN"]\nreason',
            "capabilities",
        ),
    ],
)
def test_the_configuration_is_validated(tmp_path: Path, old: str, new: str, word: str) -> None:
    target = _tree(tmp_path)
    text = (ROOT / ri.CONFIG_PATH).read_text(encoding="utf-8")
    assert old in text
    target.write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ri.ImageError, match=word):
        ri.load_config(tmp_path)


def test_a_configuration_without_inputs_is_refused(tmp_path: Path) -> None:
    target = _tree(tmp_path)
    text = (ROOT / ri.CONFIG_PATH).read_text(encoding="utf-8")
    without = re.sub(r"^inputs = \[[^\]]*\]\n", "", text, flags=re.M)
    assert without != text
    target.write_text(without, encoding="utf-8")
    with pytest.raises(ri.ImageError, match="inputs"):
        ri.load_config(tmp_path)


def test_a_symlinked_input_is_refused(tmp_path: Path) -> None:
    target = _tree(tmp_path)
    (tmp_path / "uv.lock").unlink()
    (tmp_path / "uv.lock").symlink_to(tmp_path / "pyproject.toml")
    target.write_text((ROOT / ri.CONFIG_PATH).read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(ri.ImageError, match="inside"):
        ri.load_config(tmp_path)


def test_the_build_context_holds_exactly_the_declared_inputs() -> None:
    lines = (ROOT / ri.ignore_file(IMAGE)).read_text(encoding="utf-8").splitlines()
    entries = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    assert entries[0] == "*"
    allowed = {e[1:].rstrip("/") for e in entries if e.startswith("!")}
    assert allowed == set(IMAGE.inputs)


# --- build, push and sign ------------------------------------------------------


def test_the_build_names_everything_that_shapes_the_bytes(tmp_path: Path) -> None:
    command = ri.build_command(
        ROOT, CONFIG, IMAGE, version="0.1.0", metadata=tmp_path / "m.json", dest=tmp_path / "i.tar"
    )
    joined = " ".join(command)
    assert command[:3] == ["docker", "buildx", "build"]
    assert f"--file {ROOT / CONTAINERFILE}" in joined
    assert "--platform linux/amd64,linux/arm64" in joined
    assert "--target service" in joined
    assert "--build-arg VERSION=0.1.0" in joined
    assert "--build-arg SOURCE_DATE_EPOCH=0" in joined
    assert "--provenance=false" in command
    assert "--sbom=false" in command
    assert "rewrite-timestamp=true" in joined
    assert "type=oci" in joined
    assert "push=true" not in joined
    pushed = ri.build_command(
        ROOT, CONFIG, IMAGE, version="0.1.0", metadata=tmp_path / "m.json", push="registry.test/x"
    )
    assert "name=registry.test/x/papaia-data:0.1.0" in " ".join(pushed)
    assert "push=true" in " ".join(pushed)
    # A push goes to the registry only; unpacking into the engine's store refuses
    # the fixed file times.
    assert "unpack=false" in " ".join(pushed)
    with pytest.raises(ri.ImageError, match="X.Y.Z"):
        ri.build_command(ROOT, CONFIG, IMAGE, version="0.1", metadata=tmp_path / "m", dest=None)


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        "Registry.test",
        "registry.test/x y",
        "-o=/tmp",
        "a/../b",
        "registry.test/x;id",
        "registry.test/$(id)",
        'registry.test/x" --key other "',
        "registry.test/x\nother",
        "registry.test/" + "a" * 200,
    ],
)
def test_a_prefix_that_is_no_registry_path_is_refused(tmp_path: Path, prefix: str) -> None:
    with pytest.raises(ri.ImageError, match="registry prefix"):
        ri.build_command(ROOT, CONFIG, IMAGE, version="0.1.0", metadata=tmp_path / "m", push=prefix)
    with pytest.raises(ri.ImageError, match="registry prefix"):
        ri.sign_ref(ROOT, IMAGE, prefix)


def test_the_built_digest_is_read_from_the_build_record(tmp_path: Path) -> None:
    record = tmp_path / "m.json"
    record.write_text(json.dumps({"containerimage.digest": DIGEST}), encoding="utf-8")
    assert ri.read_digest(record) == DIGEST
    record.write_text(json.dumps({"containerimage.digest": "sha256:short"}), encoding="utf-8")
    with pytest.raises(ri.ImageError):
        ri.read_digest(record)
    with pytest.raises(ri.ImageError):
        ri.read_digest(tmp_path / "missing.json")


class _Builder:
    """Stands in for buildx: records each command and writes the build record."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, digests: list[str]) -> None:
        self.commands: list[list[str]] = []
        self.digests = list(digests)
        monkeypatch.setattr(subprocess, "run", self.run)
        monkeypatch.setattr(ri, "unpack", lambda *args, **kwargs: {})
        monkeypatch.setattr(ri, "dirty_inputs", lambda root, image: [])

    def run(self, command: list[str], **kwargs: Any) -> Any:
        self.commands.append(command)
        record = Path(command[command.index("--metadata-file") + 1])
        record.write_text(
            json.dumps({"containerimage.digest": self.digests.pop(0)}), encoding="utf-8"
        )
        return subprocess.CompletedProcess(command, 0)

    @property
    def pushes(self) -> list[int]:
        return [i for i, c in enumerate(self.commands) if "push=true" in " ".join(c)]


def test_nothing_is_pushed_before_the_build_gave_the_pinned_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    other = OTHER if pinned != OTHER else DIGEST

    # Another digest: the archive build is the only command, nothing reaches a registry.
    builder = _Builder(monkeypatch, [other, pinned])
    with pytest.raises(ri.ImageError, match="nothing was pushed"):
        ri.publish(ROOT, CONFIG, IMAGE, out=tmp_path, push="registry.test/x")
    assert len(builder.commands) == 1
    assert builder.pushes == []

    # The pinned digest: first the archive build, then the push, in that order.
    builder = _Builder(monkeypatch, [pinned, pinned])
    assert ri.publish(ROOT, CONFIG, IMAGE, out=tmp_path, push="registry.test/x") == pinned
    assert builder.pushes == [1]
    assert "type=oci" in " ".join(builder.commands[0])

    # The registry build is compared as well; a difference fails the release.
    builder = _Builder(monkeypatch, [pinned, other])
    with pytest.raises(ri.ImageError, match="must not be signed"):
        ri.publish(ROOT, CONFIG, IMAGE, out=tmp_path, push="registry.test/x")
    assert builder.pushes == [1]


def test_the_command_line_pushes_through_the_checked_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    builder = _Builder(monkeypatch, [OTHER if pinned != OTHER else DIGEST])
    # The prefix comes from the environment, so no shell line ever carries it.
    monkeypatch.setenv("IMAGE_PUSH_PREFIX", "registry.test/x")
    assert ri.main(["push", "--out", str(tmp_path)]) == 2
    assert builder.pushes == []
    assert "nothing was pushed" in capsys.readouterr().err
    builder = _Builder(monkeypatch, [])
    monkeypatch.setenv("IMAGE_PUSH_PREFIX", "registry.test/$(id)")
    assert ri.main(["push", "--out", str(tmp_path)]) == 2
    assert builder.commands == []


def test_the_command_line_build_checks_the_pin_on_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    _Builder(monkeypatch, [pinned])
    assert ri.main(["build", "--out", str(tmp_path), "--verify-pin"]) == 0
    assert f"{OWN}:0.1.0@{pinned}" in capsys.readouterr().out
    _Builder(monkeypatch, [OTHER if pinned != OTHER else DIGEST])
    assert ri.main(["build", "--out", str(tmp_path), "--verify-pin"]) == 2
    assert "the delivery pins" in capsys.readouterr().err


def test_a_build_from_changed_inputs_is_refused_before_buildx_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = _Builder(monkeypatch, [DIGEST])
    monkeypatch.setattr(ri, "dirty_inputs", lambda root, image: ["apps/data/src/x.py"])
    with pytest.raises(ri.ImageError, match="uncommitted"):
        ri.build(ROOT, CONFIG, IMAGE, out=tmp_path, push=None, no_cache=False)
    assert builder.commands == []


def test_a_failing_build_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ri, "dirty_inputs", lambda root, image: [])
    monkeypatch.setattr(
        subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 1)
    )
    with pytest.raises(ri.ImageError, match="build failed"):
        ri.build(ROOT, CONFIG, IMAGE, out=tmp_path, push=None, no_cache=True)


def test_the_changed_inputs_are_read_from_git(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    source = tmp_path / "apps" / "data" / "src"
    source.mkdir(parents=True)
    (source / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "other.txt").write_text("free\n", encoding="utf-8")
    git("add", "apps")
    git("-c", "user.email=t@example.org", "-c", "user.name=t", "commit", "-qm", "base")
    assert ri.dirty_inputs(tmp_path, IMAGE) == []
    (source / "b.py").write_text("y = 2\n", encoding="utf-8")
    assert ri.dirty_inputs(tmp_path, IMAGE) == ["apps/data/src/b.py"]
    ignore = tmp_path / ri.ignore_file(IMAGE)
    ignore.parent.mkdir(parents=True)
    ignore.write_text("*\n", encoding="utf-8")
    assert ri.ignore_file(IMAGE) in ri.dirty_inputs(tmp_path, IMAGE)


def test_the_reference_to_sign_is_the_pinned_digest_behind_a_checked_prefix(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    assert ri.sign_ref(ROOT, IMAGE, "127.0.0.1:62040/unpublished") == (
        f"127.0.0.1:62040/unpublished/papaia-data@{pinned}"
    )
    monkeypatch.setenv("IMAGE_PUSH_PREFIX", "registry.test/x")
    assert ri.main(["sign-ref"]) == 0
    assert capsys.readouterr().out.strip() == f"registry.test/x/papaia-data@{pinned}"
    monkeypatch.setenv("IMAGE_PUSH_PREFIX", "registry.test/`id`")
    assert ri.main(["sign-ref"]) == 2
    refused = capsys.readouterr()
    assert refused.out == ""
    assert "registry prefix" in refused.err
    monkeypatch.delenv("IMAGE_PUSH_PREFIX")
    assert ri.main(["sign-ref"]) == 2


def test_the_scan_list_names_the_images_not_built_here(tmp_path: Path) -> None:
    foreign = ri.foreign_refs(ROOT, CONFIG)
    assert foreign
    assert not [ref for ref in foreign if ri.split_ref(ref)[0] == OWN]
    # A delivery without any other image is a broken list, not an empty scan.
    _delivery(tmp_path, {"data": SERVICE})
    with pytest.raises(ri.ImageError, match="no image"):
        ri.foreign_refs(tmp_path, _config())


def _archive(tmp_path: Path, extra: str | None = None) -> Path:
    blobs: dict[str, bytes] = {}

    def add(data: Any) -> str:
        raw = json.dumps(data).encode()
        digest = hashlib.sha256(raw).hexdigest()
        blobs[digest] = raw
        return f"sha256:{digest}"

    images = [
        {"digest": add({"arch": arch}), "platform": {"os": "linux", "architecture": arch}}
        for arch in ("amd64", "arm64")
    ]
    top = {"manifests": [{"digest": add({"manifests": images})}]}
    files = {f"blobs/sha256/{digest}": raw for digest, raw in blobs.items()}
    files |= {"index.json": json.dumps(top).encode(), "oci-layout": b"{}"}
    if extra:
        files[extra] = b"x"
    path = tmp_path / "image.oci.tar"
    with tarfile.open(path, "w") as tar:
        for name, raw in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
    return path


def test_the_archive_gives_one_layout_per_platform(tmp_path: Path) -> None:
    layouts = ri.unpack(_archive(tmp_path), tmp_path / "out", "papaia-data")
    assert set(layouts) == {"amd64", "arm64"}
    for arch, layout in layouts.items():
        assert layout.name == f"papaia-data.{arch}"
        (entry,) = json.loads((layout / "index.json").read_text())["manifests"]
        assert entry["platform"]["architecture"] == arch
        blob = layout / "blobs" / "sha256" / entry["digest"].removeprefix("sha256:")
        assert json.loads(blob.read_text()) == {"arch": arch}


@pytest.mark.parametrize("name", ["../escape", "blobs/sha256/../../x", "etc/passwd"])
def test_an_archive_with_other_entries_is_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(ri.ImageError, match="unexpected entry"):
        ri.unpack(_archive(tmp_path, extra=name), tmp_path / "out", "papaia-data")


def test_pin_writes_the_digest_into_compose_and_example(tmp_path: Path) -> None:
    services = {"data": SERVICE, "data-worker": {**SERVICE}}
    compose = _delivery(tmp_path, services)
    changed = ri.pin(tmp_path, _config().images[0], "0.1.0", OTHER)
    assert {path.name for path in changed} == {"docker-compose.yml", ".env.example"}
    assert compose.read_text(encoding="utf-8").count(f"{OWN}:0.1.0@{OTHER}") == 2
    assert f"{OWN}:0.1.0@{OTHER}" in (compose.parent / ".env.example").read_text(encoding="utf-8")
    assert ri.compose_problems(tmp_path, compose, _config()) == []
    assert ri.pinned_digest(tmp_path, _config().images[0]) == OTHER
    with pytest.raises(ri.ImageError):
        ri.pin(tmp_path, _config().images[0], "0.1.0", "sha256:nope")


def test_the_command_line_pin_reads_the_digest_of_the_last_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "images"
    out.mkdir()
    monkeypatch.setattr(ri, "pin", lambda root, image, version, digest: [])
    (out / "papaia-data.build.json").write_text(
        json.dumps({"containerimage.digest": "sha256:nope"}), encoding="utf-8"
    )
    assert ri.main(["pin", "--out", str(out)]) == 2
    (out / "papaia-data.build.json").write_text(
        json.dumps({"containerimage.digest": DIGEST}), encoding="utf-8"
    )
    assert ri.main(["pin", "--out", str(out)]) == 0


# --- the tree ------------------------------------------------------------------


def test_the_delivery_follows_the_image_rules() -> None:
    assert ri.check(ROOT) == []


def test_the_addon_compose_is_the_checked_delivery() -> None:
    names = {path.relative_to(ROOT).as_posix() for path in ri.delivery_files(ROOT)}
    assert names == {COMPOSE_REL}
    refs = ri.delivery_refs(ROOT)
    assert {ri.split_ref(ref)[0] for ref in refs} == {OWN, DB}
    assert all("@sha256:" in ref for ref in refs)


def test_the_release_version_is_one_version(monkeypatch: pytest.MonkeyPatch) -> None:
    version = ri.release_version(ROOT)
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    project = (ROOT / "apps" / "data" / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{version}"' in project
    init = (ROOT / "apps" / "data" / "src" / "papaia_data" / "__init__.py").read_text("utf-8")
    assert f'__version__ = "{version}"' in init
    assert ri.main(["version"]) == 0
    assert ri.main(["tag", f"v{version}"]) == 0
    assert ri.main(["tag", f"v{version}.1"]) == 2
    assert ri.main(["tag", version]) == 2


def test_a_version_that_differs_between_the_files_is_refused(tmp_path: Path) -> None:
    for rel in (ri.MANIFEST_PATH, ri.PROJECT_PATH, ri.PACKAGE_INIT):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text((ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    assert ri.release_version(tmp_path) == ri.release_version(ROOT)
    init = tmp_path / ri.PACKAGE_INIT
    init.write_text(re.sub(r'"[0-9.]+"', '"9.9.9"', init.read_text("utf-8")), encoding="utf-8")
    with pytest.raises(ri.ImageError, match="one version"):
        ri.release_version(tmp_path)


def test_every_root_or_capability_deviation_has_a_reason() -> None:
    assert {(d.service, d.rule, d.capabilities) for d in CONFIG.deviations} == {
        ("data-db", "root", ()),
        ("data-db", "capabilities", DB_CAPABILITIES),
        # The writer of the erasure journal the core binds in (BE-16, ADR 0026).
        ("data", "owner", ()),
        # One-shot copy of the erasure key and the volumes for that account.
        ("data-erasure-key", "root", ()),
        ("data-erasure-key", "capabilities", ("CHOWN", "DAC_READ_SEARCH")),
        # One-shot copy of the core's audit client certificate for that account.
        ("data-audit-init", "root", ()),
        ("data-audit-init", "capabilities", ("CHOWN", "DAC_OVERRIDE")),
    }
    assert all(len(d.reason) > 20 for d in CONFIG.deviations)


def test_the_database_runs_read_only_with_the_listed_capabilities_only() -> None:
    compose = yaml.safe_load((ROOT / COMPOSE_REL).read_text(encoding="utf-8"))
    database = compose["services"]["data-db"]
    assert database["read_only"] is True
    assert database["cap_drop"] == ["ALL"]
    assert tuple(sorted(database["cap_add"])) == DB_CAPABILITIES
    tmpfs = [str(entry).split(":", 1)[0] for entry in database["tmpfs"]]
    assert sorted(tmpfs) == ["/tmp", "/var/run/postgresql"]


def test_the_image_is_built_reproducibly_from_hashes() -> None:
    text = (ROOT / IMAGE.dockerfile).read_text(encoding="utf-8")
    assert "--require-hashes" in text
    # Byte code that does not depend on file times: the release build fixes them.
    assert "UV_COMPILE_BYTECODE=0" in text
    assert "--invalidation-mode unchecked-hash" in text
    assert "ARG SOURCE_DATE_EPOCH" in text
    assert "--no-log-init" in text
    assert "org.opencontainers.image.base.digest" in text


def _committed_exceptions() -> list[dict[str, Any]]:
    data = yaml.safe_load((ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    entries = data["vulnerabilities"]
    assert isinstance(entries, list)
    return entries


def test_the_exceptions_of_the_tree_load_and_hold_the_rules() -> None:
    data = yaml.safe_load((ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8"))
    today = datetime.datetime.now(tz=datetime.UTC).date()
    pinned = ri.foreign_refs(ROOT, CONFIG)
    assert ri.exception_problems(data, today, pinned=pinned) == []


# The rebuild of postgres:16.16 of 2026-11-24 (Debian 13.8) carries the fixed
# Kerberos and zlib packages; the security officer refused the entries on the
# old digest and pre-approved zstd and the gosu standard library for this one
# (decision of 2026-11-25, items 1b and 1c). Upstream re-published the tag
# after that with a rebuilt linux/riscv64 image only: the add-on follows the
# tag to the index the platform core pins, linux/amd64 and linux/arm64 alike.
POSTGRES_PIN = (
    "docker.io/library/postgres:16.16"
    "@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
)
PREVIOUS_POSTGRES_DIGEST = "07abc3f43c9395b0bdbbab36bc25ddb0e8d83cd4fcafb5fb7d6abe14ff156dd8"
PRE_APPROVED = {
    "libzstd1": {"CVE-2026-124851"},
    "zstd": {"CVE-2026-124851"},
    # The ids of gosu's Go standard library listed before the re-pin.
    "stdlib": {
        "CVE-2025-61726", "CVE-2025-61729", "CVE-2025-68121", "CVE-2026-25679",
        "CVE-2026-27145", "CVE-2026-32280", "CVE-2026-32281", "CVE-2026-32283",
        "CVE-2026-33811", "CVE-2026-33814", "CVE-2026-33818", "CVE-2026-39820",
        "CVE-2026-39821", "CVE-2026-39822", "CVE-2026-39836", "CVE-2026-42499",
        "CVE-2026-42504", "CVE-2026-56853", "CVE-2026-56858", "CVE-2026-56859",
        "CVE-2026-56860", "CVE-2026-56862", "CVE-2026-78667", "CVE-2026-78669",
        "CVE-2026-97031", "CVE-2026-111943",
    },
}  # fmt: skip
REFUSED_PACKAGES = {"libgssapi-krb5-2", "libkrb5-3", "libk5crypto3", "libkrb5support0", "zlib1g"}
# DSA-6682-1 (CVE-2026-107494, CVE-2026-124709) in the OpenSSL packages of the
# same digest: a new submission of 2026-12-04, renewed with the others on
# 2026-12-07.
OPENSSL_PACKAGES = {"libssl3t64", "openssl", "openssl-provider-legacy"}
OPENSSL_IDS = {"CVE-2026-107494", "CVE-2026-124709"}


def test_the_delivery_pins_the_rebuilt_postgres_16_16() -> None:
    compose = (ROOT / COMPOSE_REL).read_text(encoding="utf-8")
    assert f"${{PAPAIA_DATA_DB_IMAGE:-{POSTGRES_PIN}}}" in compose
    example = (ROOT / "deploy" / "papaia-addon" / ".env.example").read_text(encoding="utf-8")
    assert f"\nPAPAIA_DATA_DB_IMAGE={POSTGRES_PIN}\n" in example
    assert POSTGRES_PIN in ri.foreign_refs(ROOT, CONFIG)


def test_the_postgres_entries_hold_the_signed_renewal() -> None:
    # The entries of the 2026-11-25 pre-approval ended on 2026-12-09; the same 28
    # were renewed as a new submission on 2026-11-29 (countersigned on 2026-11-30,
    # ending 2026-12-13) and again on 2026-12-07 (the tag still pointed to the pinned
    # index, the scan gave the same findings); countersigned on 2026-12-07.
    third_party = [
        e for e in _committed_exceptions() if "image" in e and e["package"] not in OPENSSL_PACKAGES
    ]
    assert len(third_party) == sum(len(ids) for ids in PRE_APPROVED.values())
    for entry in third_party:
        assert entry["image"] == POSTGRES_PIN, entry["id"]
        assert entry["package"] in PRE_APPROVED, entry["package"]
        assert entry["id"] in PRE_APPROVED[entry["package"]], entry["id"]
        assert entry["added"] == datetime.date(2026, 12, 7), entry["id"]
        assert entry["expires"] == datetime.date(2026, 12, 21), entry["id"]
        assert entry["countersignature"] == "signed 2026-12-07", entry["id"]
        statement = " ".join(entry["statement"].split())
        for text in (
            "postgres:16.16",
            POSTGRES_PIN.split("@")[1],
            "checked 2026-12-07",
            PREVIOUS_POSTGRES_DIGEST,
            "linux/amd64",
            "linux/arm64",
            "Renewal of the entry signed on 2026-11-30",
            "new submission to the security officer on 2026-12-07",
            "countersigned on 2026-12-07",
        ):
            assert text in statement, (entry["id"], text)
    # zstd is excepted for both packages or for none.
    zstd = sorted(e["package"] for e in third_party if e["package"] in ("libzstd1", "zstd"))
    assert zstd in ([], ["libzstd1", "zstd"])


def test_the_openssl_entries_hold_the_renewal_of_2026_12_07() -> None:
    entries = [
        e for e in _committed_exceptions() if "image" in e and e["package"] in OPENSSL_PACKAGES
    ]
    assert sorted((e["id"], e["package"]) for e in entries) == sorted(
        (vid, package) for vid in OPENSSL_IDS for package in OPENSSL_PACKAGES
    )
    for entry in entries:
        where = (entry["id"], entry["package"])
        assert entry["image"] == POSTGRES_PIN, where
        assert entry["added"] == datetime.date(2026, 12, 7), where
        assert entry["expires"] == datetime.date(2026, 12, 21), where
        assert entry["countersignature"] == "signed 2026-12-07", where
        statement = " ".join(entry["statement"].split())
        for text in (
            "postgres:16.16",
            POSTGRES_PIN.split("@")[1],
            "checked 2026-12-07",
            "linux/amd64",
            "linux/arm64",
            "3.5.9-1~deb13u1",
            "3.5.10-1~deb13u1",
            "DSA-6682-1",
        ):
            assert text in statement, (where, text)


def test_no_entry_is_left_for_the_refused_kerberos_and_zlib_findings() -> None:
    entries = _committed_exceptions()
    assert not [e for e in entries if e.get("package") in REFUSED_PACKAGES]
    assert "3950ad7c3148ca2175ef1b6c36c9efbf78957ae8fbe8b3a5d7c35af50500382f" not in (
        (ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8")
    )


def test_no_file_of_the_delivery_names_the_previous_postgres_digest() -> None:
    for rel in (COMPOSE_REL, Path("deploy") / "papaia-addon" / ".env.example"):
        assert PREVIOUS_POSTGRES_DIGEST not in (ROOT / rel).read_text(encoding="utf-8"), rel
    for entry in _committed_exceptions():
        assert PREVIOUS_POSTGRES_DIGEST not in entry.get("image", ""), entry["id"]


def test_every_third_party_entry_is_scoped_to_a_pinned_digest() -> None:
    pinned = ri.foreign_refs(ROOT, CONFIG)
    for entry in _committed_exceptions():
        if "image" in entry:
            assert entry["image"] in pinned, entry["image"]
        else:
            # Own-image entries never name a third-party image.
            assert "postgres" not in str(entry), entry["id"]


# --- Makefile --------------------------------------------------------------------

CALLER = '--user "$$(id -u):$$(id -g)"'


def test_lint_runs_the_image_rule_and_the_tools_are_pinned() -> None:
    lint = re.search(r"^lint:(.*)$", _makefile(), re.M)
    assert lint is not None
    assert "check-images" in lint[1]
    for target in (
        "image-build",
        "image-pin",
        "image-sbom",
        "image-scan",
        "image-push",
        "image-sign",
        "image-verify",
        "test-images",
    ):
        assert re.search(rf"^{target}:", _makefile(), re.M), target
    for tool in ("TRIVY_IMAGE", "COSIGN_IMAGE", "REGISTRY_IMAGE"):
        value = re.search(rf"^{tool} \?= (\S+)$", _makefile(), re.M)
        assert value is not None, tool
        assert ri.pin_problems(value[1]) == [], tool


def test_the_scan_covers_both_platforms_and_fails_closed() -> None:
    recipe = _recipe("image-scan")
    # The scanner writes the complete report (every severity, fixed and not
    # fixed); the gate decides (DAT-30-A3, PLT-36-A4, docs/images.md).
    report = _variable("TRIVY_REPORT")
    assert "--format json" in report
    for dropped in ("--severity", "--ignore-unfixed", "--ignorefile", "--exit-code"):
        assert dropped not in report, dropped
        assert dropped not in recipe, dropped
    assert recipe.count("$(TRIVY_REPORT)") == 2
    assert "$(GATE)" in recipe
    assert "--scan own" in recipe
    assert "--scan foreign" in recipe
    # Reports of both platforms of every image go to one place, kept as an artifact.
    assert "$(IMAGE_OUT)/scan" in recipe or "$(SCAN_OUT)" in recipe
    # The list comes from the delivery and its failure stops the target.
    assert re.search(r"refs --foreign\)\" \|\| exit 1", recipe)
    assert re.search(r'test -n "\$\$refs" \|\|', recipe)
    assert re.search(r'image --platform "linux/\$\$arch" "\$\$ref"', recipe)
    assert recipe.count("for arch in amd64 arm64") == 2
    assert "cyclonedx" in _recipe("image-sbom")


def test_the_gate_self_test_fails_a_gate_that_stopped_gating() -> None:
    recipe = _recipe("scan-gate-selftest")
    assert "fixable.json" in recipe
    assert "no-fix.json" in recipe
    # The seeded fixable report must give exactly exit 1, the other exit 0.
    assert re.search(r"-ne 1", recipe)
    for vid in ("CVE-2026-990001", "CVE-2026-990002"):
        assert vid in recipe
    assert _variable("GATE").strip() == "$(UV_RUN) python scripts/scan_gate.py"


def test_the_tools_run_as_the_calling_user_without_capabilities() -> None:
    for name in ("TRIVY", "COSIGN_RUN"):
        call = _variable(name)
        assert CALLER in call, name
        assert "--cap-drop ALL" in call, name
        assert "--security-opt no-new-privileges:true" in call, name
    for target in ("image-sbom", "image-scan"):
        assert "docker run" not in _recipe(target), target


def test_no_recipe_puts_the_registry_prefix_or_a_key_into_a_shell_line() -> None:
    recipes = "\n".join(line for line in _makefile().splitlines() if line.startswith("\t"))
    assert "$(IMAGE_PUSH_PREFIX)" not in recipes
    assert "$(COSIGN_PRIVATE_KEY)" not in recipes
    assert "$(COSIGN_PASSWORD)" not in recipes
    assert "$(IMAGES) push" in _recipe("image-push")
    assert "docker push" not in _makefile()
    for target in ("image-sign", "image-verify"):
        recipe = _recipe(target)
        # The reference comes checked from the script; a refused prefix stops the target.
        assert re.search(r'ref="\$\$\(\$\(IMAGES\) sign-ref\)" \|\| exit', recipe), target
        assert "papaia-data@" not in recipe


def test_signing_reads_the_key_by_name_and_keeps_the_registry_out_of_the_public_log() -> None:
    sign = _recipe("image-sign")
    assert "--key env://COSIGN_PRIVATE_KEY" in sign
    assert sign.count("$(COSIGN_FLAGS)") == 2
    assert "attest" in sign
    assert "cyclonedx" in sign
    flags = re.search(r"^COSIGN_FLAGS \?= (.*)$", _makefile(), re.M)
    assert flags is not None
    assert flags[1].strip() == "--tlog-upload=false"
    # The key reaches the signing calls only, never the verification.
    assert _variable("COSIGN_KEY") == "-e COSIGN_PRIVATE_KEY -e COSIGN_PASSWORD"
    assert sign.count("$(COSIGN_RUN) $(COSIGN_KEY) ") == 2
    assert "COSIGN_PRIVATE_KEY" not in _variable("COSIGN_RUN")
    assert "$(COSIGN_KEY)" not in _recipe("image-verify")


def test_verification_checks_signature_and_list_with_the_public_key() -> None:
    verify = _recipe("image-verify")
    assert "cosign.pub:ro" in verify
    assert " verify " in verify
    assert "verify-attestation" in verify
    assert "--type cyclonedx" in verify
    assert verify.count("$(COSIGN_VERIFY_FLAGS)") == 2
    flags = re.search(r"^COSIGN_VERIFY_FLAGS \?= (.*)$", _makefile(), re.M)
    assert flags is not None
    assert flags[1].strip() == "--insecure-ignore-tlog=true"


def test_the_default_test_run_starts_no_registry() -> None:
    assert "not registry" in _recipe("test")
    assert "-m registry" in _recipe("test-images")


# --- workflow and docs -----------------------------------------------------------


def test_the_workflow_builds_lists_and_scans_every_change_and_every_night() -> None:
    workflow = _workflow()
    assert {"pull_request", "push", "schedule"} <= _triggers(workflow)
    job = workflow["jobs"]["images"]
    runs = _runs(job)
    for target in ("make image-build", "make image-sbom", "make image-scan", "make vulns"):
        assert target in runs
    assert "COSIGN" not in json.dumps(job)
    assert "secrets." not in json.dumps(job)
    assert "packages" not in json.dumps(job.get("permissions", {}))
    for each in workflow["jobs"].values():
        for step in each.get("steps", []):
            if "uses" in step:
                assert ACTION_SHA.match(step["uses"]), step["uses"]
    assert workflow["permissions"] == {"contents": "read"}


def _step(job: dict[str, Any], text: str) -> int:
    for index, step in enumerate(job["steps"]):
        if text in str(step.get("run", "")) or text in str(step.get("uses", "")):
            return index
    raise AssertionError(text)


def test_every_change_runs_the_gate_self_test_before_the_scan() -> None:
    job = _workflow()["jobs"]["images"]
    assert "if" not in job
    selftest = _step(job, "make scan-gate-selftest")
    assert "if" not in job["steps"][selftest]
    assert selftest < _step(job, "make image-scan")


def test_the_scan_reports_are_kept_for_90_days_even_when_the_scan_fails() -> None:
    job = _workflow()["jobs"]["images"]
    upload = job["steps"][_step(job, "actions/upload-artifact@")]
    assert "!cancelled()" in upload["if"]
    assert "always()" not in upload["if"]
    assert upload["with"]["name"] == "image-scan-reports"
    assert upload["with"]["path"] == "dist/images/scan/"
    assert upload["with"]["retention-days"] == 90
    assert upload["with"]["if-no-files-found"] == "error"
    assert _step(job, "make image-scan") < _step(job, "actions/upload-artifact@")


def test_no_checkout_leaves_the_token_in_the_git_config() -> None:
    checkouts = [
        step
        for each in _workflow()["jobs"].values()
        for step in each.get("steps", [])
        if str(step.get("uses", "")).startswith("actions/checkout@")
    ]
    assert len(checkouts) == 3
    for step in checkouts:
        assert step["with"]["persist-credentials"] is False


def test_only_a_version_tag_on_the_default_branch_pushes_and_signs() -> None:
    release = _workflow()["jobs"]["release"]
    assert release["if"] == "startsWith(github.ref, 'refs/tags/v')"
    assert "images" in release["needs"]
    assert release["environment"] == "release"
    assert release["permissions"] == {"contents": "read", "packages": "write"}
    steps = release["steps"]
    assert steps[0]["with"]["fetch-depth"] == 0
    runs = [str(step.get("run", "")) for step in steps]
    guard = next(i for i, run in enumerate(runs) if "merge-base --is-ancestor" in run)
    later = [i for i, run in enumerate(runs) if "docker login" in run or "make image-" in run]
    assert later
    assert guard < min(later)
    joined = "\n".join(runs)
    assert "release_images.py tag" in joined
    assert joined.count("make image-push") == 1
    assert joined.index("image-scan") < joined.index("make image-push")
    assert joined.index("make image-push") < joined.index("make image-sign")
    assert joined.index("make image-sign") < joined.index("make image-verify")
    text = WORKFLOW.read_text(encoding="utf-8")
    assert not re.search(r"COSIGN_(PRIVATE_KEY|PASSWORD):\s*[^$\s]", text)


def test_the_docs_name_the_rules_the_settings_and_the_open_decision() -> None:
    docs = DOCS.read_text(encoding="utf-8")
    for text in (
        "make check-images",
        "environment `release`",
        "`v*`",
        "--tlog-upload=false",
        "--insecure-ignore-tlog",
        "Open decision",
        "make image-verify",
        "data-db",
    ):
        assert text in docs, text


def test_the_docs_state_the_gate_rule_the_report_and_the_monthly_review() -> None:
    docs = DOCS.read_text(encoding="utf-8")
    for text in (
        "## Findings",
        "no-fix.txt",
        "image-scan-reports",
        "step summary",
        "14 days",
        "### Monthly review",
        "| Date | Run | Counts per image | Actions |",
        "countersignature",
    ):
        assert text in docs, text
    header = (ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8").split("vulnerabilities:")[0]
    assert "docs/images.md" in header
    assert "Monthly review" in header


# --- accepted findings -------------------------------------------------------------

EXCEPTION = {
    "id": "CVE-2026-0001",
    "purls": ["pkg:deb/debian/example"],
    "statement": "no fixed package yet; the code is not reached",
    "expired_at": datetime.date(2026, 12, 31),
}
TODAY = datetime.date(2026, 11, 22)


def test_a_scoped_dated_exception_passes() -> None:
    assert ri.exception_problems({"vulnerabilities": [EXCEPTION]}, TODAY) == []
    by_path = {k: v for k, v in EXCEPTION.items() if k != "purls"} | {"paths": ["usr/bin/x"]}
    assert ri.exception_problems({"vulnerabilities": [by_path]}, TODAY) == []
    as_text = EXCEPTION | {"expired_at": "2026-12-31"}
    assert ri.exception_problems({"vulnerabilities": [as_text]}, TODAY) == []
    assert ri.exception_problems(None, TODAY) == []


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"purls": None}, "paths or purls"),
        ({"purls": []}, "paths or purls"),
        ({"purls": "pkg:deb/debian/example"}, "paths or purls"),
        ({"expired_at": datetime.date(2027, 2, 21)}, "90 days"),
        ({"expired_at": "2026-13-45"}, "date"),
        ({"expired_at": datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)}, "date"),
        ({"expired_at": None}, "date"),
        ({"statement": "short"}, "statement"),
        ({"id": "anything"}, "id"),
        ({"note": "x"}, "unknown"),
    ],
)
def test_a_broken_exception_is_reported(change: dict[str, Any], word: str) -> None:
    entry = {k: v for k, v in (EXCEPTION | change).items() if v is not None}
    found = "\n".join(ri.exception_problems({"vulnerabilities": [entry]}, TODAY))
    assert word in found


PG = f"{DB}:16.16@{DIGEST}"
THIRD_PARTY = {
    "id": "CVE-2026-0001",
    "image": PG,
    "package": "libexample1",
    "statement": "Debian fix available, upstream image not rebuilt yet",
    "added": datetime.date(2026, 11, 22),
    "expires": datetime.date(2026, 12, 6),
    "countersignature": "pending",
}


def test_a_third_party_entry_of_14_days_for_a_pinned_digest_passes() -> None:
    data = {"vulnerabilities": [THIRD_PARTY, EXCEPTION]}
    assert ri.exception_problems(data, TODAY, pinned=[PG]) == []
    signed = THIRD_PARTY | {"countersignature": "signed 2026-11-22"}
    assert ri.exception_problems({"vulnerabilities": [signed]}, TODAY, pinned=[PG]) == []
    untagged = THIRD_PARTY | {"image": f"{DB}@{DIGEST}"}
    assert ri.exception_problems({"vulnerabilities": [untagged]}, TODAY, pinned=[PG]) == []


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"expires": datetime.date(2026, 12, 7)}, "14 days"),
        ({"expires": datetime.date(2026, 11, 21)}, "after"),
        ({"expires": "2026-12-6"}, "date"),
        ({"added": datetime.date(2026, 11, 23)}, "future"),
        ({"image": f"{DB}:16.16"}, "digest"),
        ({"image": f"{DB}:16.16@{OTHER}"}, "not pinned"),
        ({"image": f"{DB}:16.15@{DIGEST}"}, "not pinned"),
        ({"package": None}, "package"),
        ({"package": "a b"}, "package"),
        ({"countersignature": "yes"}, "countersignature"),
        ({"countersignature": "signed 2026-11-21"}, "countersignature"),
        ({"statement": "short"}, "statement"),
        ({"purls": ["pkg:deb/debian/libexample1"]}, "unknown"),
        ({"expired_at": datetime.date(2026, 12, 6)}, "unknown"),
    ],
)
def test_a_wider_third_party_entry_is_refused(change: dict[str, Any], word: str) -> None:
    entry = {k: v for k, v in (THIRD_PARTY | change).items() if v is not None}
    found = "\n".join(ri.exception_problems({"vulnerabilities": [entry]}, TODAY, pinned=[PG]))
    assert word in found


def test_an_expired_third_party_entry_is_refused() -> None:
    data = {"vulnerabilities": [THIRD_PARTY]}
    assert ri.exception_problems(data, datetime.date(2026, 12, 6), pinned=[PG]) == []
    found = ri.exception_problems(data, datetime.date(2026, 12, 7), pinned=[PG])
    assert "expired" in "\n".join(found)


def test_a_third_party_entry_listed_twice_is_refused() -> None:
    data = {"vulnerabilities": [THIRD_PARTY, THIRD_PARTY]}
    assert "twice" in "\n".join(ri.exception_problems(data, TODAY, pinned=[PG]))


def test_other_shapes_of_the_exception_file_are_refused() -> None:
    assert ri.exception_problems({"misconfigurations": []}, TODAY)
    assert ri.exception_problems({"vulnerabilities": ["CVE-2026-0001"]}, TODAY)
    assert ri.exception_problems(["CVE-2026-0001"], TODAY)


def test_built_names_the_last_build_for_the_scan_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / f"{IMAGE.short}.build.json").write_text(
        json.dumps({"containerimage.digest": DIGEST}), encoding="utf-8"
    )
    assert ri.main(["built", "--out", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == f"{OWN}:{ri.release_version(ROOT)}@{DIGEST}"
    (tmp_path / f"{IMAGE.short}.build.json").write_text("{}", encoding="utf-8")
    assert ri.main(["built", "--out", str(tmp_path)]) == 2


# --- the pin check of release branches --------------------------------------------

# Push runs of a release branch and pull requests into one; every other run builds
# without the check (main, schedule, tags: the tag job checks on its own).
PIN_CHECK = (
    "${{ startsWith(github.ref, 'refs/heads/releases/')"
    " || startsWith(github.base_ref, 'releases/') }}"
)


def test_release_branches_and_pull_requests_into_them_build_with_the_pin_check() -> None:
    workflow = _workflow()
    on = workflow["on"] if "on" in workflow else workflow[True]  # type: ignore[index]
    assert "releases/**" in on["push"]["branches"]
    # Every pull request runs the job, those into a release branch included.
    assert not (on["pull_request"] or {}).get("branches")
    job = workflow["jobs"]["images"]
    step = job["steps"][_step(job, "make image-build")]
    assert step["id"] == "build"
    assert step["env"] == {"PIN_CHECK": PIN_CHECK}
    checked, separator, plain = str(step["run"]).partition("\nelse\n")
    assert separator, step["run"]
    assert checked.startswith('if [[ "${PIN_CHECK}" == "true" ]]; then\n')
    assert checked.strip().endswith("make image-build IMAGE_BUILD_FLAGS=--verify-pin")
    assert plain.strip() == "make image-build\nfi"


def test_every_run_writes_the_built_reference_and_the_manifests_into_the_step_summary() -> None:
    job = _workflow()["jobs"]["images"]
    report = _step(job, "make image-summary")
    assert _step(job, "make image-build") < report < _step(job, "make image-sbom")
    step = job["steps"][report]
    # Also when the pin check failed: the summary names the digest to pin.
    assert step["if"] == "${{ !cancelled() && steps.build.outcome != 'skipped' }}"
    assert step["run"].strip() == 'make image-summary >> "${GITHUB_STEP_SUMMARY}"'
    assert "$(IMAGES) summary --out $(IMAGE_OUT)" in _recipe("image-summary")


def _manifest_digest(arch: str) -> str:
    # The archive of _archive() holds {"arch": arch} as the manifest of each platform.
    return "sha256:" + hashlib.sha256(json.dumps({"arch": arch}).encode()).hexdigest()


def test_the_summary_names_the_built_reference_the_pin_and_each_platform(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "images"
    ri.unpack(_archive(tmp_path), out, IMAGE.short)
    version = ri.release_version(ROOT)
    pinned = ri.pinned_digest(ROOT, IMAGE)
    other = OTHER if pinned != OTHER else DIGEST
    record = out / f"{IMAGE.short}.build.json"
    record.write_text(json.dumps({"containerimage.digest": other}), encoding="utf-8")
    assert ri.main(["summary", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert f"| Built | `{OWN}:{version}@{other}` |" in text
    assert f"| Pinned | `{OWN}:{version}@{pinned}` |" in text
    assert "differs from the pin" in text
    for arch in ("amd64", "arm64"):
        assert f"| linux/{arch} | `{_manifest_digest(arch)}` |" in text
    record.write_text(json.dumps({"containerimage.digest": pinned}), encoding="utf-8")
    assert ri.main(["summary", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "equals the pin" in text
    assert "differs" not in text


def test_the_summary_without_a_build_record_or_layouts_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ri.main(["summary", "--out", str(tmp_path)]) == 2
    assert "no build record" in capsys.readouterr().err
    (tmp_path / f"{IMAGE.short}.build.json").write_text(
        json.dumps({"containerimage.digest": DIGEST}), encoding="utf-8"
    )
    assert ri.main(["summary", "--out", str(tmp_path)]) == 2
    assert "no platform layout of papaia-data for linux/amd64" in capsys.readouterr().err


def test_verify_pin_compares_the_pin_with_the_build_record_or_a_given_digest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    other = OTHER if pinned != OTHER else DIGEST
    (tmp_path / f"{IMAGE.short}.build.json").write_text(
        json.dumps({"containerimage.digest": pinned}), encoding="utf-8"
    )
    assert ri.main(["verify-pin", "--out", str(tmp_path)]) == 0
    assert f"{OWN}:{ri.release_version(ROOT)}@{pinned}" in capsys.readouterr().out
    assert ri.main(["verify-pin", "--out", str(tmp_path), "--digest", other]) == 2
    assert f"built {other}, the delivery pins {pinned}" in capsys.readouterr().err
    assert ri.main(["verify-pin", "--out", str(tmp_path), "--digest", "sha256:nope"]) == 2
    assert "sha256 digest" in capsys.readouterr().err


def test_the_pin_targets_take_the_digest_of_the_ci_build() -> None:
    given = "$(if $(IMAGE_DIGEST),--digest '$(IMAGE_DIGEST)')"
    assert f"$(IMAGES) pin --out $(IMAGE_OUT) {given}" in _recipe("image-pin")
    assert f"$(IMAGES) verify-pin --out $(IMAGE_OUT) {given}" in _recipe("image-verify-pin")


def test_the_docs_state_the_branch_check_and_the_emulation_note() -> None:
    docs = DOCS.read_text(encoding="utf-8")
    for text in (
        "### Pin check on release branches",
        "`releases/**`",
        "IMAGE_BUILD_FLAGS=--verify-pin",
        "make image-summary",
        "make image-pin IMAGE_DIGEST=",
        "make image-verify-pin IMAGE_DIGEST=",
        "emulation",
    ):
        assert text in docs, text


def test_the_virtual_environment_keeps_no_install_time() -> None:
    # uv records the time of installing a wheel from a path (the vendored kit) in
    # uv_cache.json of its dist-info; that file made every build of the same
    # tree give another digest. The build stage removes it and its RECORD line.
    text = (ROOT / CONTAINERFILE).read_text(encoding="utf-8")
    run = next(
        args for kind, args in ri._instructions(text) if kind == "RUN" and "uv pip install" in args
    )
    assert "find /opt/venv -path '*.dist-info/uv_cache.json' -delete" in run
    assert "sed -i '/[.]dist-info[/]uv_cache[.]json,/d'" in run
    assert run.index("uv pip install") < run.index("-delete")


def test_the_release_builder_runs_the_buildkit_of_the_workflow() -> None:
    # Another BuildKit version writes another image history, so a digest built
    # locally equals the CI build only with the BuildKit of the workflow.
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    pinned = re.search(r"^BUILDKIT_IMAGE := (\S+)$", makefile, flags=re.MULTILINE)
    assert pinned is not None
    assert re.fullmatch(r"docker\.io/moby/buildkit:v[0-9.]+@sha256:[0-9a-f]{64}", pinned[1])
    assert _workflow()["env"]["BUILDKIT_IMAGE"] == pinned[1]
    recipe = makefile.split("\nrelease-builder:", 1)[1].split("\n\n", 1)[0]
    assert "--driver docker-container" in recipe
    assert "--driver-opt image=$(BUILDKIT_IMAGE)" in recipe
    assert "grep -Fq 'image=\"$(BUILDKIT_IMAGE)\"'" in recipe
    docs = DOCS.read_text(encoding="utf-8")
    assert "make release-builder" in docs
    assert "BUILDX_BUILDER=papaia-data-release" in docs
