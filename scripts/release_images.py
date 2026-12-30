"""Image rules of the add-on and the release build (DAT-30, PLT-36, PLT-37).

``check``     holds the compose file of the add-on and the Dockerfile to the
              rules: each image is named ``name:version@sha256:digest`` (never
              ``latest``, ``dev`` or a branch), the example environment names
              the same pins, the manifest the same versions, nothing is built
              at install time, and every container runs read only, without
              capabilities and as a numeric user other than 0. A service that
              needs root or a capability, or runs as the account of the
              core's configuration directory (``owner``), is listed with its
              reason in ``deploy/images/images.toml``.
``build``     builds the image for both platforms from the declared inputs, with
              fixed times and without attestations inside the index, so the
              same tree gives the same digest; into an OCI archive with one
              layout per platform for the scanner.
``push``      builds the archive again, and only when it gives the pinned digest
              issues the build that names the registry (``IMAGE_PUSH_PREFIX``).
``pin``       writes the digest of the last build (or a given one) into the
              compose file and ``.env.example``.
``verify-pin`` fails unless the delivery pins the digest of the last build (or
              a given one, such as the digest of the CI build).
``summary``   the built reference, the pin and the manifest of each platform
              of the last build, as Markdown for the step summary of CI.
``sign-ref``  prints ``prefix/name@digest`` of the pinned image: the one
              reference that is signed and verified.
``packages``  reads the CycloneDX lists of the built image (``make image-sbom``)
              and fails when either platform carries a Debian package older
              than its floor in ``deploy/images/images.toml`` (``[[package]]``:
              the first version with the fix of a high or critical finding).
``tag``       checks that the tag is the version of the release and refuses
              while any entry of ``security/exceptions.yaml`` lacks the
              countersignature ``signed YYYY-MM-DD`` (no release with a pending
              entry; the scan gate of the milestone branches accepts them).
``upstream``  resolves the tag of every pinned third-party image that has an
              exception entry (registry index only, anonymous) and fails when
              the tag points to another digest than the pin: re-pin within 3
              working days.
``core-list`` reads the image list of the newest core release and fails when it
              names the repository of a pinned third-party image without its
              tag and digest: that core refuses to install the add-on.
``refs``, ``pinned``, ``built`` and ``version`` print what the release steps need.

``check`` also holds ``security/exceptions.yaml`` to its rules; the decision on
the scan reports is ``scan_gate.py``.

Standard library and PyYAML only.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = "deploy/images/images.toml"
DELIVERY_GLOB = "deploy/papaia-addon/**/docker-compose*.yml"
MANIFEST_PATH = "deploy/papaia-addon/papaia-app.yaml"
# The package of the image: its project and its ``__version__`` carry the release version.
PROJECT_PATH = "apps/data/pyproject.toml"
PACKAGE_INIT = "apps/data/src/papaia_data/__init__.py"
EXCEPTIONS_PATH = "security/exceptions.yaml"
EXCEPTION_DAYS = 90
# A fixable finding of a third-party image whose distribution ships the fix but
# whose upstream image is not rebuilt yet: one digest, one package, 14 days.
THIRD_PARTY_DAYS = 14
_OWN_FIELDS = {"id", "paths", "purls", "statement", "expired_at"}
_THIRD_PARTY_FIELDS = {
    "id",
    "image",
    "package",
    "statement",
    "added",
    "expires",
    "countersignature",
}
# The registry prefix of a release reaches the script through the environment,
# never through a shell line.
PREFIX_VARIABLE = "IMAGE_PUSH_PREFIX"
MOVING = {"latest", "dev", "main", "master", "edge", "nightly", "stable", "head", "snapshot"}
RULES = ("root", "capabilities", "owner")
# The account of the core's configuration directory, from the core's .env: the
# owner of the erasure journal file the core binds into a writer service
# (contract generation 14). It may be root, so it is a deviation of its own.
OWNER_USER = "${UID:-1000}:${GID:-1000}"
# Namespaces of the host a delivery never joins, and host directories it never
# mounts: the root and the directories that hold the runtime socket.
HOST_NAMESPACES = ("network_mode", "pid", "ipc", "userns_mode", "uts", "cgroup")
HOST_DIRECTORIES = ("/", "/var", "/run", "/var/run")
_SOCKET_PARENTS = ("/run/", "/var/run/")
_VARIABLE_DEFAULT = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*:?-([^}]*)\}")
_UNCONFINED = re.compile(r"^(seccomp|apparmor|systempaths)[:=]unconfined$")
_LABEL_OFF = re.compile(r"^label[:=]disable$")
_CAPABILITY = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")
_USER = re.compile(r"^[0-9]{1,10}(?::[0-9]{1,10})?$")
_EXCEPTION_ID = re.compile(r"^(CVE|GHSA|DSA|DLA|TEMP)-[A-Za-z0-9-]+$")
_PACKAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._~-]{0,99}$")
_SIGNED = re.compile(r"^signed (\d{4}-\d{2}-\d{2})$")
_NAME = re.compile(
    r"^[a-z0-9]+(?:[._-][a-z0-9]+)*(?::[0-9]{1,5})?(?:/[a-z0-9]+(?:[._-]+[a-z0-9]+)*)*$"
)
_TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_VERSION_TAG = re.compile(r"^v?[0-9]+\.[0-9]+(?:\.[0-9]+){0,2}(?:[.-][0-9A-Za-z]+)*$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_VARIABLE = re.compile(r"^\$\{(?P<var>[A-Z][A-Z0-9_]*)(?::-(?P<default>[^}\s]*))?[^}]*\}$")
_PREFIX = re.compile(
    r"^[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]{1,5})?(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*$"
)
_SEMVER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
# A Debian package name and version (Debian Policy 5.6.1, 5.6.12).
_DEB_NAME = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,99}$")
_DEB_VERSION = re.compile(
    r"^(?:(?P<epoch>[0-9]{1,9}):)?(?P<upstream>[0-9][A-Za-z0-9.+~:-]*?)"
    r"(?:-(?P<revision>[A-Za-z0-9.+~]+))?$"
)
_MAX_DEB_VERSION = 200
# apt options and sources that switch off the signature checks or allow a downgrade.
_APT_UNSIGNED = (
    "--allow-unauthenticated",
    "--allow-insecure-repositories",
    "AllowInsecureRepositories",
    "AllowDowngradeToInsecureRepositories",
    "AllowUnauthenticated",
    "trusted=yes",
    "check-valid-until=no",
)
_APT_SEPARATORS = {"&&", "||", ";", "|"}
_MAX_TEXT = 500
# The weekly look at the upstream tags reads the registry index only: anonymous,
# HTTPS, no redirect, bounded in size and time (docs/images.md).
DOCKER_HUB = "registry-1.docker.io"
_INDEX_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
_MAX_INDEX = 4 * 1024 * 1024
_MAX_TOKEN_REPLY = 64 * 1024
_REGISTRY_TIMEOUT = 30
# The default branch of the core holds its newest release and the image list of it.
CORE_FILES = "https://raw.githubusercontent.com/Fidonis/papaia/main"
_MAX_CORE_FILE = 1024 * 1024
_CHALLENGE = re.compile(r'^Bearer\s+(?P<params>(?:[a-z]+="[^"]*"\s*,?\s*)+)$')
_CHALLENGE_PARAM = re.compile(r'([a-z]+)="([^"]*)"')
_TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]{1,16384}$")
_SHOWN = 120
_MAX_PREFIX = 200
_MAX_CAPABILITIES = 20
_MIN_REASON = 20


class ImageError(Exception):
    """A configuration, build or pin that cannot be used."""


@dataclass(frozen=True)
class OwnImage:
    name: str
    variable: str
    dockerfile: str
    target: str
    inputs: tuple[str, ...]

    @property
    def short(self) -> str:
        return self.name.rsplit("/", 1)[-1]


def ignore_file(image: OwnImage) -> str:
    """The build context filter of ``image``: ``<Containerfile>.dockerignore`` next to it."""
    return f"{image.dockerfile}.dockerignore"


@dataclass(frozen=True)
class Deviation:
    compose: str
    service: str
    rule: str
    reason: str
    capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class Floor:
    """The first version of a Debian package that carries the fix of ``finding``."""

    name: str
    minimum: str
    finding: str


@dataclass(frozen=True)
class Config:
    platforms: tuple[str, ...]
    images: tuple[OwnImage, ...]
    deviations: tuple[Deviation, ...]
    floors: tuple[Floor, ...] = ()


# --- configuration -------------------------------------------------------------


def _texts(entry: object, allowed: set[str], where: str) -> dict[str, str]:
    if not isinstance(entry, dict):
        raise ImageError(f"{where}: a table is expected")
    unknown = sorted(set(entry) - allowed)
    missing = sorted(allowed - set(entry))
    if unknown or missing:
        raise ImageError(f"{where}: unknown fields {unknown}, missing fields {missing}")
    for key, value in entry.items():
        if not isinstance(value, str) or not value.strip() or len(value) > _MAX_TEXT:
            raise ImageError(f"{where}.{key}: a non-empty text of at most {_MAX_TEXT} characters")
    return entry


def _inside(root: Path, rel: object, where: str, *, directory: bool = False) -> str:
    path = Path(str(rel))
    target = root / path
    exists = target.is_file() or (directory and target.is_dir())
    if (
        not isinstance(rel, str)
        or path.is_absolute()
        or ".." in path.parts
        or target.is_symlink()
        or not exists
    ):
        raise ImageError(f"{where}: {rel!r} is not a path inside the repository")
    return path.as_posix()


def _capabilities(listed: object, rule: str, where: str) -> tuple[str, ...]:
    """The capability names of a deviation: required for ``capabilities``, refused else."""
    if rule != "capabilities":
        if listed is not None:
            raise ImageError(f"{where}: capabilities belongs to the rule 'capabilities' only")
        return ()
    if (
        not isinstance(listed, list)
        or not listed
        or len(listed) > _MAX_CAPABILITIES
        or not all(isinstance(c, str) and _CAPABILITY.match(c) for c in listed)
        or len(set(listed)) != len(listed)
    ):
        raise ImageError(
            f"{where}: capabilities must list each added capability once, like ['CHOWN']"
        )
    return tuple(sorted(listed))


def _image(root: Path, raw: object, where: str) -> OwnImage:
    inputs = raw.get("inputs") if isinstance(raw, dict) else None
    plain = {k: v for k, v in raw.items() if k != "inputs"} if isinstance(raw, dict) else raw
    entry = _texts(plain, {"name", "variable", "dockerfile", "target"}, where)
    if not _NAME.match(entry["name"]) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", entry["variable"]):
        raise ImageError(f"{where}: name or variable is not well formed")
    if not re.fullmatch(r"[a-z][a-z0-9-]*", entry["target"]):
        raise ImageError(f"{where}: target is not a stage name")
    if not isinstance(inputs, list) or not inputs or len(set(map(str, inputs))) != len(inputs):
        raise ImageError(f"{where}: inputs must list each file or directory of the build once")
    checked = tuple(_inside(root, item, f"{where}.inputs", directory=True) for item in inputs)
    dockerfile = _inside(root, entry["dockerfile"], where)
    return OwnImage(entry["name"], entry["variable"], dockerfile, entry["target"], checked)


def load_config(root: Path) -> Config:
    """Read and validate ``deploy/images/images.toml``; unknown fields are refused."""
    try:
        data = tomllib.loads((root / CONFIG_PATH).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ImageError(f"{CONFIG_PATH}: {exc}") from exc
    unknown = sorted(set(data) - {"version", "platforms", "image", "deviation", "package"})
    if unknown:
        raise ImageError(f"{CONFIG_PATH}: unknown fields {unknown}")
    if data.get("version") != 1:
        raise ImageError(f"{CONFIG_PATH}: version must be 1")
    platforms = data.get("platforms")
    if (
        not isinstance(platforms, list)
        or not platforms
        or not all(isinstance(p, str) and re.fullmatch(r"linux/[a-z0-9]+", p) for p in platforms)
    ):
        raise ImageError(f"{CONFIG_PATH}: platforms must be a list like ['linux/amd64']")
    images = tuple(
        _image(root, raw, f"{CONFIG_PATH}: image[{index}]")
        for index, raw in enumerate(data.get("image") or [])
    )
    if not images:
        raise ImageError(f"{CONFIG_PATH}: no image declared")
    deviations = []
    for index, raw in enumerate(data.get("deviation") or []):
        where = f"{CONFIG_PATH}: deviation[{index}]"
        listed = raw.get("capabilities") if isinstance(raw, dict) else None
        plain = (
            {k: v for k, v in raw.items() if k != "capabilities"} if isinstance(raw, dict) else raw
        )
        entry = _texts(plain, {"compose", "service", "rule", "reason"}, where)
        if entry["rule"] not in RULES:
            raise ImageError(f"{where}: rule must be one of {list(RULES)}")
        capabilities = _capabilities(listed, entry["rule"], where)
        compose = _inside(root, entry["compose"], where)
        deviations.append(
            Deviation(compose, entry["service"], entry["rule"], entry["reason"], capabilities)
        )
    return Config(tuple(platforms), images, tuple(deviations), _floors(data.get("package")))


def _floors(raw: object) -> tuple[Floor, ...]:
    """The ``[[package]]`` tables: one floor per Debian package."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ImageError(f"{CONFIG_PATH}: package must be a list of tables")
    floors: list[Floor] = []
    for index, item in enumerate(raw):
        where = f"{CONFIG_PATH}: package[{index}]"
        entry = _texts(item, {"name", "minimum", "finding"}, where)
        if not _DEB_NAME.match(entry["name"]):
            raise ImageError(f"{where}: name is not a Debian package name")
        debian_version(entry["minimum"])
        if not _EXCEPTION_ID.match(entry["finding"]):
            raise ImageError(f"{where}: finding names no finding")
        if any(floor.name == entry["name"] for floor in floors):
            raise ImageError(f"{where}: {entry['name']} is listed twice")
        floors.append(Floor(entry["name"], entry["minimum"], entry["finding"]))
    return tuple(floors)


# --- references ----------------------------------------------------------------


def split_ref(ref: str) -> tuple[str, str | None, str | None]:
    """``name[:tag][@digest]`` as (name, tag, digest)."""
    rest, _, digest = ref.partition("@")
    name, tag = rest, None
    colon = rest.rfind(":")
    if colon > rest.rfind("/"):
        name, tag = rest[:colon], rest[colon + 1 :]
    return name, tag, digest or None


def pin_problems(ref: str) -> list[str]:
    """Why ``ref`` is not ``name:version@sha256:digest``; empty when it is."""
    name, tag, digest = split_ref(ref)
    problems = []
    if not _NAME.match(name):
        problems.append("the name is not a lowercase image name")
    if tag is None:
        problems.append("no tag")
    elif not _TAG.match(tag) or set(re.split(r"[._-]", tag.lower())) & MOVING:
        problems.append(f"the tag {tag!r} moves (latest, dev or a branch are refused)")
    elif not _VERSION_TAG.match(tag):
        problems.append(f"the tag {tag!r} names no fixed version")
    if digest is None:
        problems.append("no digest (name:version@sha256:...)")
    elif not _DIGEST.match(digest):
        problems.append("the digest is not sha256 with 64 hex digits")
    return problems


# --- compose file --------------------------------------------------------------


def delivery_files(root: Path) -> list[Path]:
    """Compose files of the delivery (the add-on package)."""
    return sorted(path for path in root.glob(DELIVERY_GLOB) if path.is_file())


def _image_of(service: dict[str, Any]) -> tuple[str | None, str | None]:
    """(variable, reference) of a service's ``image``."""
    raw = str(service.get("image") or "").strip()
    found = _VARIABLE.match(raw)
    if found:
        return found["var"], found["default"]
    return None, raw or None


def _example(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    pairs = (
        re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", line)
        for line in path.read_text(encoding="utf-8").splitlines()
    )
    return {m[1]: m[2].strip() for m in pairs if m}


def _manifest(path: Path) -> tuple[str | None, dict[str, str]]:
    if not path.is_file():
        return None, {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    components = {
        str(c["image_var"]): str(c.get("version"))
        for c in data.get("components") or []
        if isinstance(c, dict) and c.get("image_var")
    }
    return (str(data["version"]) if data.get("version") is not None else None), components


def _nonroot_user(user: object) -> bool | None:
    """True for a numeric user that is not 0, False for root, None when not numeric.

    Only ``uid[:gid]`` in decimal digits counts as numeric; the uid is compared as
    a number, so ``00`` or ``0000:1`` are root as well.
    """
    text = str(user)
    if isinstance(user, bool) or not _USER.match(text):
        return False if text.split(":", 1)[0] == "root" else None
    return int(text.split(":", 1)[0]) != 0


def _mount_problems(service: dict[str, Any]) -> list[str]:
    """The runtime socket, the host root and the directories that hold the socket."""
    problems = []
    for volume in service.get("volumes") or []:
        if isinstance(volume, dict):
            source = str(volume.get("source") or "")
        else:
            source = _VARIABLE_DEFAULT.sub(r"\1", str(volume)).split(":", 1)[0]
        source = _VARIABLE_DEFAULT.sub(r"\1", source).strip()
        if "docker.sock" in source or "containerd.sock" in source:
            problems.append("mounting the container runtime socket is refused")
        if not source.startswith("/"):
            continue
        # normpath keeps a leading "//"; the kernel reads it as "/".
        path = "/" + posixpath.normpath(source).lstrip("/")
        if path in HOST_DIRECTORIES or path.startswith(_SOCKET_PARENTS):
            problems.append(
                f"mounting the host directory {source} is refused"
                " (the host root or a directory with the runtime socket)"
            )
    return problems


def _escape_problems(service: dict[str, Any]) -> list[str]:
    """Settings that leave the container's confinement; no deviation can allow them."""
    problems = []
    for key in HOST_NAMESPACES:
        value = str(service.get(key) or "").strip().lower()
        if value == "host":
            problems.append(f"{key}: the host namespace is refused")
        elif value.startswith(("container:", "service:")):
            problems.append(f"{key}: the namespace of another container is refused")
    for option in service.get("security_opt") or []:
        text = str(option).strip().lower()
        if _UNCONFINED.match(text):
            problems.append(f"security_opt {option}: an unconfined profile is refused")
        elif _LABEL_OFF.match(text):
            problems.append(f"security_opt {option}: switching the label off is refused")
        elif text.startswith("no-new-privileges") and text != "no-new-privileges:true":
            problems.append(f"security_opt {option}: contradicts no-new-privileges:true")
    if service.get("devices") or service.get("device_cgroup_rules"):
        problems.append("devices are refused")
    if service.get("group_add"):
        problems.append("group_add: additional groups are refused")
    if service.get("sysctls"):
        problems.append("sysctls: kernel settings are refused")
    return problems + _mount_problems(service)


def _service_problems(name: str, service: dict[str, Any]) -> tuple[list[str], set[str]]:
    """Problems of one service and the rules it deviates from."""
    problems, deviates = [], set()
    if "build" in service:
        problems.append("build: a delivery runs released images only")
    if service.get("read_only") is not True:
        problems.append("read_only must be true")
    if service.get("cap_drop") != ["ALL"]:
        problems.append("cap_drop must be [ALL]")
    if "no-new-privileges:true" not in (service.get("security_opt") or []):
        problems.append("security_opt lacks no-new-privileges:true")
    if service.get("privileged"):
        problems.append("privileged is refused")
    problems += _escape_problems(service)
    if service.get("cap_add"):
        deviates.add("capabilities")
    if "user" not in service:
        # Without `user` the image decides, and an image can change between pins.
        deviates.add("root")
    elif service["user"] == OWNER_USER:
        deviates.add("owner")
    else:
        nonroot = _nonroot_user(service["user"])
        if nonroot is None:
            problems.append("user must be numeric (uid[:gid])")
        elif not nonroot:
            deviates.add("root")
    return [f"{name}: {p}" for p in problems], deviates


def compose_problems(root: Path, compose: Path, config: Config) -> list[str]:
    """Rule findings of one compose file with its manifest and example environment."""
    rel = compose.relative_to(root).as_posix()
    data = yaml.safe_load(compose.read_text(encoding="utf-8")) or {}
    services = data.get("services") or {}
    own = {image.name: image for image in config.images}
    version, components = _manifest(compose.parent / "papaia-app.yaml")
    example = _example(compose.parent / ".env.example")
    mine = [d for d in config.deviations if d.compose == rel]
    allowed = {(d.service, d.rule) for d in mine}
    listed = {d.service: tuple(sorted(d.capabilities)) for d in mine if d.rule == "capabilities"}
    problems: list[str] = []
    found: set[tuple[str, str]] = set()
    for name, service in services.items():
        if not isinstance(service, dict):
            continue
        variable, ref = _image_of(service)
        if not ref:
            problems.append(f"{name}: image has no default (${{VAR:-name:version@sha256:...}})")
        else:
            problems += [f"{name}: image {ref}: {p}" for p in pin_problems(ref)]
            ref_name, tag, _ = split_ref(ref)
            image = own.get(ref_name)
            if image and variable != image.variable:
                problems.append(f"{name}: {ref_name} must be set through {image.variable}")
            if image and version and tag != version:
                problems.append(f"{name}: image tag {tag} is not the manifest version {version}")
            if variable in components and tag != components[variable]:
                problems.append(
                    f"{name}: image tag {tag} is not the component version {components[variable]}"
                )
            if variable and example.get(variable) != ref:
                problems.append(f"{name}: .env.example does not name {variable}={ref}")
        service_problems, deviates = _service_problems(name, service)
        problems += service_problems
        found |= {(name, rule) for rule in deviates}
        added = tuple(sorted(str(c) for c in service.get("cap_add") or []))
        if name in listed and added and added != listed[name]:
            problems.append(
                f"{name}: capabilities {list(added)} are not the listed {list(listed[name])}"
                f" in {CONFIG_PATH}"
            )
    problems += [
        f"{service}: {rule} without a reason in {CONFIG_PATH}"
        for service, rule in sorted(found - allowed)
    ]
    problems += [
        f"{service}: stale deviation {rule} in {CONFIG_PATH}"
        for service, rule in sorted(allowed - found)
    ]
    return [f"{rel}: {p}" for p in problems]


# --- Containerfile ----------------------------------------------------------------


def _instructions(text: str) -> list[tuple[str, str]]:
    joined = re.sub(r"\\\n", " ", text)
    lines = (line.strip() for line in joined.splitlines())
    parts = (line.split(None, 1) for line in lines if line and not line.startswith("#"))
    return [(p[0].upper(), p[1] if len(p) > 1 else "") for p in parts]


def _declared(source: str, inputs: tuple[str, ...]) -> bool:
    path = posixpath.normpath(source.rstrip("/"))
    return any(path == item or path.startswith(f"{item}/") for item in inputs)


def _copy_problems(tokens: list[str], stages: list[str], image: OwnImage) -> list[str]:
    """A ``COPY`` reads an earlier stage, a pinned image or a declared input."""
    source = next((t[7:] for t in tokens if t.startswith("--from=")), None)
    if source is not None:
        if source in stages or source.isdigit():
            return []
        return [f"COPY --from={source}: {p}" for p in pin_problems(source)]
    paths = [t for t in tokens if not t.startswith("--")][:-1]
    return [
        f"COPY {p}: not a declared input of {CONFIG_PATH}"
        for p in paths
        if not _declared(p, image.inputs)
    ]


def dockerfile_problems(root: Path, image: OwnImage) -> list[str]:
    """Pinned bases, declared inputs, hashed dependencies, a labelled non-root target."""
    problems: list[str] = []
    stages: list[str] = []
    users: dict[str, str] = {}
    labelled: set[str] = set()
    current = ""
    for word, args in _instructions((root / image.dockerfile).read_text(encoding="utf-8")):
        tokens = [t for t in args.split() if not t.startswith("--platform=")]
        if word == "FROM" and tokens:
            if tokens[0] not in stages:
                problems += [f"FROM {tokens[0]}: {p}" for p in pin_problems(tokens[0])]
            named = len(tokens) == 3 and tokens[1].upper() == "AS"  # noqa: PLR2004
            current = tokens[2] if named else str(len(stages))
            stages.append(current)
        elif word == "ADD":
            problems.append("ADD is refused; COPY a declared input")
        elif word == "COPY":
            problems += _copy_problems(tokens, stages, image)
        elif word == "RUN":
            problems += _run_problems(args)
        elif word == "USER":
            users[current] = args.strip()
        elif word == "LABEL" and 'org.opencontainers.image.version="${VERSION}"' in args:
            labelled.add(current)
    if image.target not in stages:
        problems.append(f"no stage named {image.target}")
    else:
        if not _nonroot_user(users.get(image.target, "root")):
            problems.append(f"stage {image.target}: USER must be a numeric user other than 0")
        if image.target not in labelled:
            problems.append(
                f"stage {image.target}: no label org.opencontainers.image.version from VERSION"
            )
    return [f"{image.dockerfile}: {p}" for p in problems]


def _run_problems(args: str) -> list[str]:
    """Hashed Python dependencies and exact Debian packages."""
    problems = []
    if "pip install" in args and "--require-hashes" not in args:
        problems.append("pip install without --require-hashes")
    if re.search(r"\bapt(-get|itude)?\b", args):
        problems += apt_problems(args)
    return problems


def _apt_installs(tokens: list[str]) -> list[list[str]]:
    """The arguments after each ``apt-get install`` up to the end of its command."""
    calls: list[list[str]] = []
    for index, word in enumerate(tokens):
        if word == "install" and "apt-get" in tokens[max(0, index - 8) : index]:
            rest: list[str] = []
            for item in tokens[index + 1 :]:
                if item in _APT_SEPARATORS:
                    break
                rest.append(item)
            calls.append(rest)
    return calls


def apt_problems(args: str) -> list[str]:
    """Debian packages only in exact versions, with the signature checks of apt on.

    ``apt-get install`` names each package as ``name=version`` with
    ``--no-install-recommends``; nothing switches the signature checks off,
    allows a downgrade or upgrades the whole system, and the same step removes
    the package lists again.
    """
    problems: list[str] = []
    tokens = args.replace(";", " ; ").split()
    if any(t in ("apt", "aptitude") for t in tokens):
        problems.append("apt: use apt-get install with exact versions")
    if any(marker in args for marker in _APT_UNSIGNED):
        problems.append("apt: the signature checks of apt stay on")
    if "--allow-downgrades" in args or "--allow-change-held-packages" in args:
        problems.append("apt: no downgrade and no change of held packages")
    if re.search(r"\bapt-get\b[^&|;]*\s(upgrade|dist-upgrade|full-upgrade)(\s|$)", args):
        problems.append("apt: no upgrade of the whole system; name each package")
    installs = _apt_installs(tokens)
    for rest in installs:
        if "--no-install-recommends" not in rest:
            problems.append("apt-get install without --no-install-recommends")
        for package in (t for t in rest if not t.startswith("-")):
            name, _, version = package.partition("=")
            if not _DEB_NAME.match(name) or not version:
                problems.append(f"apt-get install {package}: an exact version name=version")
                continue
            try:
                debian_version(version)
            except ImageError:
                problems.append(f"apt-get install {package}: an exact version name=version")
    if installs and "rm -rf /var/lib/apt/lists/*" not in args:
        problems.append("apt-get install: the same step removes /var/lib/apt/lists/*")
    return problems


# --- Debian packages of the image ------------------------------------------------


def debian_version(text: str) -> tuple[int, str, str]:
    """``(epoch, upstream, revision)`` of a Debian version, or an error."""
    found = _DEB_VERSION.fullmatch(text) if len(text) <= _MAX_DEB_VERSION else None
    if found is None or (found["revision"] is None and text.endswith("-")):
        raise ImageError(f"{text!r} is not a Debian version")
    upstream = found["upstream"]
    if ":" in upstream and found["epoch"] is None:
        raise ImageError(f"{text!r} is not a Debian version")
    return int(found["epoch"] or 0), upstream, found["revision"] or "0"


def _order(char: str) -> int:
    # dpkg: a tilde sorts before everything, even the end; letters before other signs.
    if char == "~":
        return -1
    if char.isalpha():
        return ord(char)
    return ord(char) + 256


def _compare_part(left: str, right: str) -> int:
    """Compare one upstream version or revision the way dpkg does."""
    while left or right:
        text_l = re.match(r"[^0-9]*", left)[0]  # type: ignore[index]
        text_r = re.match(r"[^0-9]*", right)[0]  # type: ignore[index]
        for index in range(max(len(text_l), len(text_r))):
            a = _order(text_l[index]) if index < len(text_l) else 0
            b = _order(text_r[index]) if index < len(text_r) else 0
            if a != b:
                return -1 if a < b else 1
        left, right = left[len(text_l) :], right[len(text_r) :]
        digits_l = re.match(r"[0-9]*", left)[0]  # type: ignore[index]
        digits_r = re.match(r"[0-9]*", right)[0]  # type: ignore[index]
        number_l, number_r = int(digits_l or 0), int(digits_r or 0)
        if number_l != number_r:
            return -1 if number_l < number_r else 1
        left, right = left[len(digits_l) :], right[len(digits_r) :]
    return 0


def compare_debian_versions(left: str, right: str) -> int:
    """Below 0, 0 or above 0 as ``left`` is older than, equal to or newer than ``right``."""
    epoch_l, upstream_l, revision_l = debian_version(left)
    epoch_r, upstream_r, revision_r = debian_version(right)
    if epoch_l != epoch_r:
        return -1 if epoch_l < epoch_r else 1
    return _compare_part(upstream_l, upstream_r) or _compare_part(revision_l, revision_r)


def _deb_arch(purl: str) -> str | None:
    query = purl.partition("?")[2]
    for pair in query.split("&"):
        key, _, value = pair.partition("=")
        if key == "arch":
            return value
    return None


def _components(sbom: object) -> list[object]:
    components = sbom.get("components") if isinstance(sbom, dict) else None
    if not isinstance(components, list):
        raise ImageError("not a CycloneDX list with components")
    return components


def deb_versions(components: list[object], name: str, arch: str) -> list[str]:
    """The versions of the Debian package ``name`` for ``arch`` in a CycloneDX list."""
    versions = []
    for component in components:
        if not isinstance(component, dict):
            continue
        purl = component.get("purl")
        if not isinstance(purl, str) or not purl.startswith(f"pkg:deb/debian/{name}@"):
            continue
        if _deb_arch(purl) not in (arch, "all"):
            continue
        version = component.get("version")
        if not isinstance(version, str):
            raise ImageError(f"{name}: the list gives no version")
        debian_version(version)
        versions.append(version)
    return versions


def package_problems(sbom: object, arch: str, floors: tuple[Floor, ...]) -> list[str]:
    """Why the CycloneDX list of ``linux/<arch>`` misses a floor."""
    components = _components(sbom)
    problems = []
    for floor in floors:
        found = deb_versions(components, floor.name, arch)
        if not found:
            problems.append(f"{floor.name}: not in the list of linux/{arch}")
        problems += [
            f"{floor.name} {version} is older than {floor.minimum} ({floor.finding})"
            for version in found
            if compare_debian_versions(version, floor.minimum) < 0
        ]
    return problems


def check_packages(config: Config, image: OwnImage, out: Path) -> list[str]:
    """One line per floor and platform, or an error naming every miss."""
    lines: list[str] = []
    problems: list[str] = []
    for platform in config.platforms:
        arch = platform.split("/", 1)[1]
        path = out / f"{image.short}.{arch}.cdx.json"
        try:
            sbom = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ImageError(f"{path}: no CycloneDX list; run make image-sbom ({exc})") from exc
        found = package_problems(sbom, arch, config.floors)
        problems += [f"{image.short} {platform}: {problem}" for problem in found]
        for floor in config.floors:
            versions = ", ".join(deb_versions(_components(sbom), floor.name, arch))
            lines.append(
                f"{image.short} {platform}: {floor.name} {versions} (floor {floor.minimum})"
            )
    if problems:
        raise ImageError("; ".join(problems))
    return lines


# --- accepted findings -----------------------------------------------------------


def as_date(value: object) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return None
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _scope(entry: dict[str, Any]) -> bool:
    """At least one of ``paths`` and ``purls``, each a list of non-empty texts."""
    scopes = [entry[key] for key in ("paths", "purls") if key in entry]
    return bool(scopes) and all(
        isinstance(scope, list)
        and scope
        and all(isinstance(item, str) and item.strip() for item in scope)
        for scope in scopes
    )


def _reason(entry: dict[str, Any], where: str) -> list[str]:
    statement = entry.get("statement")
    if not isinstance(statement, str) or not _MIN_REASON < len(statement.strip()) <= _MAX_TEXT * 4:
        return [f"{where}: statement must give the reason"]
    return []


def _own_entry_problems(entry: dict[str, Any], where: str, today: datetime.date) -> list[str]:
    """An entry for the own image: scoped, reasoned and limited to 90 days."""
    problems = []
    unknown = sorted(set(entry) - _OWN_FIELDS)
    if unknown:
        problems.append(f"{where}: unknown fields {unknown}")
    if not _scope(entry):
        problems.append(f"{where}: paths or purls must name where the finding is accepted")
    problems += _reason(entry, where)
    end = as_date(entry.get("expired_at"))
    limit = today + datetime.timedelta(days=EXCEPTION_DAYS)
    if end is None:
        problems.append(f"{where}: expired_at must be a date YYYY-MM-DD")
    elif end > limit:
        problems.append(
            f"{where}: expired_at {end} is more than {EXCEPTION_DAYS} days ahead of {today}"
        )
    return problems


def pinned_match(image: str, pinned: Collection[str]) -> str | None:
    """The pinned reference ``image`` names (same name and digest, same tag if it has one)."""
    name, tag, digest = split_ref(image)
    for ref in pinned:
        ref_name, ref_tag, ref_digest = split_ref(ref)
        if (name, digest) == (ref_name, ref_digest) and tag in (None, ref_tag):
            return ref
    return None


def _image_problems(image: object, where: str, pinned: Collection[str]) -> list[str]:
    if not isinstance(image, str) or len(image) > _MAX_PREFIX * 2:
        return [f"{where}: image must name repository@sha256:digest"]
    name, _, digest = split_ref(image)
    if not _NAME.match(name) or digest is None or not _DIGEST.match(digest):
        return [f"{where}: image must name repository@sha256:digest (digest scope)"]
    if pinned_match(image, pinned) is None:
        return [f"{where}: image {image} is not pinned by the delivery; remove the entry"]
    return []


def _term_problems(entry: dict[str, Any], where: str, today: datetime.date) -> list[str]:
    added, expires = as_date(entry.get("added")), as_date(entry.get("expires"))
    problems = []
    if added is None:
        problems.append(f"{where}: added must be a date YYYY-MM-DD")
    elif added > today:
        problems.append(f"{where}: added {added} lies in the future")
    if expires is None:
        problems.append(f"{where}: expires must be a date YYYY-MM-DD")
    elif expires < today:
        problems.append(f"{where}: expired on {expires}; rebuild, re-pin or remove the entry")
    if added is not None and expires is not None:
        if expires <= added:
            problems.append(f"{where}: expires {expires} must lie after added {added}")
        elif expires - added > datetime.timedelta(days=THIRD_PARTY_DAYS):
            problems.append(
                f"{where}: expires {expires} is more than {THIRD_PARTY_DAYS} days after added"
            )
    signature = entry.get("countersignature")
    if signature != "pending":
        signed = _SIGNED.match(signature) if isinstance(signature, str) else None
        day = as_date(signed[1]) if signed else None
        if day is None or day > today or (added is not None and day < added):
            problems.append(
                f"{where}: countersignature must be 'pending' or 'signed YYYY-MM-DD' "
                "(not before added, not in the future)"
            )
    return problems


def _third_party_problems(
    entry: dict[str, Any], where: str, today: datetime.date, pinned: Collection[str]
) -> list[str]:
    """A fixable finding of one pinned third-party digest and one package, 14 days at most."""
    problems = []
    unknown = sorted(set(entry) - _THIRD_PARTY_FIELDS)
    if unknown:
        problems.append(f"{where}: unknown fields {unknown}")
    problems += _image_problems(entry.get("image"), where, pinned)
    package = entry.get("package")
    if not isinstance(package, str) or not _PACKAGE.match(package):
        problems.append(f"{where}: package must name one package")
    problems += _reason(entry, where)
    return problems + _term_problems(entry, where, today)


def exception_problems(
    data: object, today: datetime.date, *, pinned: Collection[str] = ()
) -> list[str]:
    """Why an entry of the exception file does not hold its rules (docs/images.md).

    An entry with ``image`` is a third-party entry: one pinned digest, one
    package, at most 14 days, countersignature pending or signed. Any other entry
    is an entry of the own image: scoped by paths or purls, at most 90 days.
    """
    if data is None:
        return []
    if not isinstance(data, dict) or set(data) - {"vulnerabilities"}:
        return [f"{EXCEPTIONS_PATH}: only the list 'vulnerabilities' is allowed"]
    entries = data.get("vulnerabilities") or []
    if not isinstance(entries, list):
        return [f"{EXCEPTIONS_PATH}: 'vulnerabilities' must be a list"]
    problems = []
    seen: set[tuple[str, ...]] = set()
    for index, entry in enumerate(entries):
        where = f"{EXCEPTIONS_PATH}: vulnerabilities[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: a table is expected")
            continue
        if not _EXCEPTION_ID.match(str(entry.get("id"))):
            problems.append(f"{where}: id names no finding")
        if "image" in entry:
            problems += _third_party_problems(entry, where, today, pinned)
            key = (
                "image",
                str(entry.get("id")),
                str(entry.get("image")),
                str(entry.get("package")),
            )
            if key in seen:
                problems.append(f"{where}: the same id, image and package are listed twice")
            seen.add(key)
        else:
            problems += _own_entry_problems(entry, where, today)
    return problems


def _shown(value: object) -> str:
    """A value of the exception file as printed: one line, bounded."""
    text = " ".join(str(value).split())
    return text if len(text) <= _SHOWN else text[: _SHOWN - 3] + "..."


def unsigned_entries(data: object) -> list[str]:
    """Every entry without the countersignature ``signed YYYY-MM-DD``, by id, package and image.

    A release needs every entry signed (R2); an entry of the own image has no
    countersignature and therefore always stops a release. A file of another
    shape is named as well: a release never starts from an unreadable list.
    """
    if data is None:
        return []
    entries = data.get("vulnerabilities") if isinstance(data, dict) else None
    if entries is None and isinstance(data, dict) and not set(data) - {"vulnerabilities"}:
        return []
    if not isinstance(entries, list):
        return [f"{EXCEPTIONS_PATH}: 'vulnerabilities' must be a list"]
    lines = []
    for index, entry in enumerate(entries):
        where = f"{EXCEPTIONS_PATH}: vulnerabilities[{index}]"
        if not isinstance(entry, dict):
            lines.append(f"{where}: a table is expected")
            continue
        signature = entry.get("countersignature")
        if isinstance(signature, str) and _SIGNED.match(signature):
            continue
        state = "pending" if signature == "pending" else "no countersignature"
        image = entry.get("image", "own image")
        lines.append(
            f"{where}: {_shown(entry.get('id'))} package {_shown(entry.get('package', '-'))}"
            f" image {_shown(image)}: {state}"
        )
    return lines


def release_problems(root: Path) -> list[str]:
    """Why no release may be tagged from this tree's exception file (R2)."""
    path = root / EXCEPTIONS_PATH
    if not path.is_file():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return [f"{EXCEPTIONS_PATH}: {exc}"]
    return unsigned_entries(data)


# --- upstream tags of excepted third-party images -----------------------------------

Fetch = Callable[[str, str, str], bytes]


def registry_location(name: str) -> tuple[str, str]:
    """``(host, repository)`` of an image name; ``docker.io`` and bare names are Docker Hub."""
    first, _, rest = name.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        host, repository = first, rest
    else:
        host, repository = "docker.io", name
    if host == "docker.io":
        host = DOCKER_HUB
        if "/" not in repository:
            repository = f"library/{repository}"
    return host, repository


def token_url(challenge: str, repository: str) -> str:
    """The anonymous token request of a ``Bearer`` challenge, for pulling ``repository`` only."""
    match = _CHALLENGE.match(challenge.strip())
    params = dict(_CHALLENGE_PARAM.findall(match["params"])) if match else {}
    realm = urllib.parse.urlsplit(params.get("realm", ""))
    if realm.scheme != "https" or not realm.hostname or realm.query or realm.fragment:
        raise ImageError("the registry sent no anonymous HTTPS token challenge")
    query = {"scope": f"repository:{repository}:pull"}
    if params.get("service"):
        query["service"] = params["service"]
    return f"{realm.geturl()}?{urllib.parse.urlencode(sorted(query.items()))}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


def _get(url: str, headers: dict[str, str], limit: int) -> bytes:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ImageError("the registry is read over HTTPS only")
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 - https only, checked above
    with opener.open(request, timeout=_REGISTRY_TIMEOUT) as reply:
        body: bytes = reply.read(limit + 1)
    if len(body) > limit:
        raise ImageError(f"{urllib.parse.urlsplit(url).hostname}: reply larger than {limit} bytes")
    return body


def fetch_index(host: str, repository: str, tag: str) -> bytes:
    """The index (or manifest) the tag points to now, as the registry sends it; no sign-in."""
    if not _NAME.match(f"{host}/{repository}") or not _TAG.match(tag):
        raise ImageError(f"{host}/{repository}:{tag} is no image reference")
    url = f"https://{host}/v2/{repository}/manifests/{tag}"
    headers = {"Accept": ", ".join(_INDEX_TYPES)}
    try:
        try:
            return _get(url, headers, _MAX_INDEX)
        except urllib.error.HTTPError as exc:
            if exc.code != HTTPStatus.UNAUTHORIZED:
                raise
            challenge = exc.headers.get("WWW-Authenticate", "")
        reply = json.loads(_get(token_url(challenge, repository), {}, _MAX_TOKEN_REPLY))
        token = reply.get("token") or reply.get("access_token") if isinstance(reply, dict) else None
        if not isinstance(token, str) or not _TOKEN.match(token):
            raise ImageError(f"{host}: the token reply holds no token")
        return _get(url, headers | {"Authorization": f"Bearer {token}"}, _MAX_INDEX)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = exc.code if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
        raise ImageError(f"{host}/{repository}:{tag}: registry not readable ({reason})") from None


def upstream_drift(refs: Sequence[str], fetch: Fetch) -> list[str]:
    """Each pinned reference whose tag now points to another digest, with tag, pin and digest."""
    problems = []
    for ref in refs:
        name, tag, pinned = split_ref(ref)
        if tag is None or pinned is None:
            raise ImageError(f"{ref}: a pinned reference names a tag and a digest")
        host, repository = registry_location(name)
        current = "sha256:" + hashlib.sha256(fetch(host, repository, tag)).hexdigest()
        if current != pinned:
            problems.append(
                f"{name}:{tag}: pinned {pinned}, the tag now points to {current};"
                " re-pin within 3 working days and review its exception entries (docs/images.md)"
            )
    return problems


def excepted_refs(root: Path, config: Config) -> list[str]:
    """The pinned third-party references that an entry of the exception file names."""
    path = root / EXCEPTIONS_PATH
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
    entries = data.get("vulnerabilities") if isinstance(data, dict) else None
    images = [e["image"] for e in entries or [] if isinstance(e, dict) and "image" in e]
    pinned = foreign_refs(root, config)
    refs = {pinned_match(image, pinned) for image in images if isinstance(image, str)}
    return sorted(ref for ref in refs if ref is not None)


def _upstream(root: Path, config: Config) -> int:
    refs = excepted_refs(root, config)
    problems = upstream_drift(refs, fetch_index)
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"image-upstream: {len(refs)} excepted pinned images, {len(problems)} moved tags")
    return 1 if problems else 0


def fetch_core_list() -> tuple[str, bytes]:
    """``(version, image list)`` of the newest core release; public files, no sign-in."""
    try:
        version = _get(f"{CORE_FILES}/VERSION", {}, _MAX_CORE_FILE).decode("ascii").strip()
        if not _SEMVER.match(version):
            raise ImageError("the core's VERSION is not X.Y.Z")
        return version, _get(f"{CORE_FILES}/compat/suite-{version}.yaml", {}, _MAX_CORE_FILE)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = exc.code if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
        raise ImageError(f"image list of the core not readable ({reason})") from None


def core_list_problems(refs: Sequence[str], version: str, text: bytes) -> list[str]:
    """Each pinned reference the core refuses: its repository is listed, but not
    this tag with this digest. An operator can accept an unlisted repository only."""
    listed: dict[tuple[str, str], dict[str, str]] = {}
    try:
        for repo in yaml.safe_load(text)["repos"]:
            for image in repo["images"]:
                tags = listed.setdefault(registry_location(image["name"]), {})
                tags[str(image["tag"])] = image["digest"]
    except (yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
        raise ImageError(f"image list of core {version}: {type(exc).__name__}") from None
    if not listed:
        raise ImageError(f"image list of core {version} names no image")
    problems = []
    for ref in refs:
        name, tag, digest = split_ref(ref)
        known = listed.get(registry_location(name))
        if known is None or (tag is not None and known.get(tag) == digest):
            continue
        same = sorted(t for t, d in known.items() if d == digest)
        hint = f"; it lists this digest as {', '.join(same)}" if same else ""
        problems.append(
            f"{ref}: core {version} lists the repository, not this tag and digest{hint}"
        )
    return problems


def _core_list(root: Path, config: Config) -> int:
    refs = foreign_refs(root, config)
    version, text = fetch_core_list()
    problems = core_list_problems(refs, version, text)
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"core-list: {len(refs)} pinned images, core {version} refuses {len(problems)}")
    return 1 if problems else 0


def check(root: Path, today: datetime.date | None = None) -> list[str]:
    """Every finding of the tree."""
    config = load_config(root)
    problems: list[str] = []
    for image in config.images:
        problems += dockerfile_problems(root, image)
    for compose in delivery_files(root):
        problems += compose_problems(root, compose, config)
    exceptions = root / EXCEPTIONS_PATH
    if exceptions.is_file():
        try:
            data = yaml.safe_load(exceptions.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            return [*problems, f"{EXCEPTIONS_PATH}: {exc}"]
        today = today or datetime.datetime.now(tz=datetime.UTC).date()
        problems += exception_problems(data, today, pinned=foreign_refs(root, config))
    return problems


def delivery_refs(root: Path) -> list[str]:
    """Every image reference the delivery names, once."""
    refs = set()
    for compose in delivery_files(root):
        services = (yaml.safe_load(compose.read_text(encoding="utf-8")) or {}).get("services") or {}
        refs |= {ref for _, ref in map(_image_of, services.values()) if ref}
    return sorted(refs)


def foreign_refs(root: Path, config: Config) -> list[str]:
    """The pinned images not built here; an empty list is an error, never an empty scan."""
    own = {image.name for image in config.images}
    refs = [ref for ref in delivery_refs(root) if split_ref(ref)[0] not in own]
    if not refs:
        raise ImageError("the delivery names no image besides the ones built here")
    return refs


# --- version, build and pin ------------------------------------------------------


def release_version(root: Path) -> str:
    """The version of the release: manifest, project and package name one ``X.Y.Z``."""
    version, _ = _manifest(root / MANIFEST_PATH)
    project = tomllib.loads((root / PROJECT_PATH).read_text(encoding="utf-8"))["project"]
    package = re.search(
        r'^__version__ = "([^"]+)"$',
        (root / PACKAGE_INIT).read_text(encoding="utf-8"),
        re.M,
    )
    if (
        not version
        or not _SEMVER.match(version)
        or project.get("version") != version
        or package is None
        or package[1] != version
    ):
        raise ImageError(
            f"{MANIFEST_PATH}, {PROJECT_PATH} and papaia_data.__version__ must name"
            " one version X.Y.Z"
        )
    return version


def checked_prefix(prefix: object) -> str:
    """``host[:port][/path]`` in lowercase and nothing else, or an error."""
    if not isinstance(prefix, str) or not _PREFIX.fullmatch(prefix) or len(prefix) > _MAX_PREFIX:
        raise ImageError(f"registry prefix {prefix!r} is not host[:port][/path] in lowercase")
    return prefix


def sign_ref(root: Path, image: OwnImage, prefix: object) -> str:
    """``prefix/name@digest`` of the pinned image: the one reference signed and verified."""
    return f"{checked_prefix(prefix)}/{image.short}@{pinned_digest(root, image)}"


def build_command(
    root: Path,
    config: Config,
    image: OwnImage,
    *,
    version: str,
    metadata: Path,
    dest: Path | None = None,
    push: str | None = None,
) -> list[str]:
    """The buildx call; every setting that shapes the bytes is named."""
    if not _SEMVER.match(version):
        raise ImageError(f"version {version!r} is not X.Y.Z")
    output = ["rewrite-timestamp=true", "oci-mediatypes=true", "compression=gzip"]
    if push is not None:
        prefix = checked_prefix(push)
        # unpack=false: the engine's own image store would refuse the fixed times.
        output = [
            "type=image",
            f"name={prefix}/{image.short}:{version}",
            "push=true",
            "unpack=false",
            *output,
        ]
    elif dest is not None:
        output = ["type=oci", f"dest={dest}", *output]
    else:
        raise ImageError("either an archive or a registry prefix is needed")
    return [
        "docker", "buildx", "build",
        "--file", str(root / image.dockerfile),
        "--target", image.target,
        "--platform", ",".join(config.platforms),
        "--provenance=false", "--sbom=false",
        "--build-arg", f"VERSION={version}",
        "--build-arg", "SOURCE_DATE_EPOCH=0",
        "--metadata-file", str(metadata),
        "--output", ",".join(output),
        str(root),
    ]  # fmt: skip


def read_digest(metadata: Path) -> str:
    """The digest of the built index from the build record of buildx."""
    try:
        digest = json.loads(metadata.read_text(encoding="utf-8")).get("containerimage.digest")
    except (OSError, ValueError, AttributeError) as exc:
        raise ImageError(f"{metadata}: no build record ({exc})") from exc
    if not isinstance(digest, str) or not _DIGEST.match(digest):
        raise ImageError(f"{metadata}: the build recorded no sha256 digest")
    return digest


def dirty_inputs(root: Path, image: OwnImage) -> list[str]:
    """Inputs of the build that differ from the commit, new files included."""
    done = subprocess.run(
        [
            "git", "-C", str(root), "status", "--porcelain", "--untracked-files=all", "--",
            *image.inputs, image.dockerfile, ignore_file(image),
        ],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise ImageError(f"git status failed: {done.stderr.strip()}")
    return [line[3:] for line in done.stdout.splitlines() if line.strip()]


def unpack(archive: Path, out: Path, short: str) -> dict[str, Path]:
    """One OCI layout per platform from the archive of a build, for the scanner.

    The blobs are unpacked once (``<short>.oci``); ``<short>.<arch>`` holds an
    index that names the image of that platform only.
    """
    layout = out / f"{short}.oci"
    shutil.rmtree(layout, ignore_errors=True)
    allowed = re.compile(r"(blobs(/sha256(/[0-9a-f]{64})?)?|index\.json|oci-layout)/?")
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            if not (member.isdir() or member.isfile()) or not allowed.fullmatch(member.name):
                raise ImageError(f"{archive}: unexpected entry {member.name!r}")
        tar.extractall(layout, filter="data")

    def blob(digest: str) -> Any:
        if not _DIGEST.match(digest):
            raise ImageError(f"{archive}: {digest!r} is not a sha256 digest")
        return json.loads((layout / "blobs" / "sha256" / digest[7:]).read_text(encoding="utf-8"))

    result = {}
    try:
        top = json.loads((layout / "index.json").read_text(encoding="utf-8"))["manifests"][0]
        for entry in blob(top["digest"])["manifests"]:
            platform = entry.get("platform") or {}
            arch = str(platform.get("architecture"))
            if platform.get("os") != "linux" or not re.fullmatch(r"[a-z0-9]+", arch):
                continue
            target = out / f"{short}.{arch}"
            shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True)
            (target / "blobs").symlink_to(Path("..") / layout.name / "blobs")
            shutil.copy(layout / "oci-layout", target / "oci-layout")
            index = {"schemaVersion": 2, "manifests": [entry]}
            (target / "index.json").write_text(json.dumps(index), encoding="utf-8")
            result[arch] = target
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ImageError(f"{archive}: not the archive of a multi-platform build ({exc})") from exc
    return result


def build(
    root: Path, config: Config, image: OwnImage, *, out: Path, push: str | None, no_cache: bool
) -> str:
    """Build from the committed inputs; into an archive, or to a registry."""
    version = release_version(root)
    changed = dirty_inputs(root, image)
    if changed:
        raise ImageError(f"{image.name}: uncommitted inputs {changed[:5]}; commit them first")
    out.mkdir(parents=True, exist_ok=True)
    metadata = out / f"{image.short}.build.json"
    dest = None if push is not None else out / f"{image.short}.oci.tar"
    command = build_command(
        root, config, image, version=version, metadata=metadata, dest=dest, push=push
    )
    if no_cache:
        command.insert(3, "--no-cache")
    done = subprocess.run(command, check=False, env={**os.environ, "SOURCE_DATE_EPOCH": "0"})
    if done.returncode != 0:
        raise ImageError(f"{image.name}: build failed (exit {done.returncode})")
    if dest is not None:
        unpack(dest, out, image.short)
    return read_digest(metadata)


def publish(root: Path, config: Config, image: OwnImage, *, out: Path, push: str) -> str:
    """Push the image, and only the pinned one.

    The archive build runs first and must give the digest the delivery pins;
    until then no command names a registry. The registry build then reuses that
    build and is compared again.
    """
    checked_prefix(push)
    pinned = pinned_digest(root, image)
    built = build(root, config, image, out=out, push=None, no_cache=False)
    if built != pinned:
        raise ImageError(
            f"{image.name}: built {built}, the delivery pins {pinned}; nothing was pushed"
        )
    pushed = build(root, config, image, out=out, push=push, no_cache=False)
    if pushed != pinned:
        raise ImageError(
            f"{image.name}: the registry build gave {pushed}, the delivery pins {pinned};"
            f" the tag {release_version(root)} in {push} names an image that must not be"
            " signed: remove it from the registry"
        )
    return pushed


def _pin_targets(root: Path) -> list[Path]:
    composes = delivery_files(root)
    examples = [c.parent / ".env.example" for c in composes]
    return [*composes, *(e for e in examples if e.is_file())]


def pinned_digest(root: Path, image: OwnImage) -> str:
    """The one digest the delivery pins for ``image``."""
    digests = {split_ref(ref)[2] for ref in delivery_refs(root) if split_ref(ref)[0] == image.name}
    found = {digest for digest in digests if digest}
    if len(digests) != 1 or not found:
        raise ImageError(
            f"{image.name}: the delivery pins {len(found)} digests"
            f"{' and a reference without one' if None in digests else ''}, expected exactly one"
        )
    return str(digests.pop())


def pin(root: Path, image: OwnImage, version: str, digest: str) -> list[Path]:
    """Write ``name:version@digest`` wherever the delivery names the image."""
    if not _DIGEST.match(digest) or not _SEMVER.match(version):
        raise ImageError("pin needs a version X.Y.Z and a sha256 digest")
    pattern = re.compile(
        rf"(?<![A-Za-z0-9._/]){re.escape(image.name)}:[A-Za-z0-9_.-]+(?:@sha256:[0-9a-f]+)?"
    )
    changed = []
    for path in _pin_targets(root):
        text = path.read_text(encoding="utf-8")
        new = pattern.sub(f"{image.name}:{version}@{digest}", text)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(path)
    return changed


# --- command line ----------------------------------------------------------------


def check_pin(root: Path, image: OwnImage, digest: str) -> None:
    """Fail unless the delivery pins exactly ``digest`` for ``image``."""
    if not _DIGEST.match(digest):
        raise ImageError(f"{digest!r} is not a sha256 digest")
    pinned = pinned_digest(root, image)
    if digest != pinned:
        raise ImageError(f"{image.name}: built {digest}, the delivery pins {pinned}")


def platform_manifests(out: Path, short: str, platforms: Sequence[str]) -> dict[str, str]:
    """The manifest digest of each platform layout that ``unpack`` wrote."""
    found = {}
    for platform in platforms:
        index = out / f"{short}.{platform.split('/')[-1]}" / "index.json"
        if not index.is_file():
            raise ImageError(f"{out}: no platform layout of {short} for {platform}")
        try:
            digest = json.loads(index.read_text(encoding="utf-8"))["manifests"][0]["digest"]
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise ImageError(f"{index}: not a platform layout ({exc})") from exc
        if not isinstance(digest, str) or not _DIGEST.match(digest):
            raise ImageError(f"{index}: no sha256 digest")
        found[platform] = digest
    return found


def build_summary(root: Path, config: Config, image: OwnImage, out: Path) -> str:
    """Markdown for the step summary: built reference, pin and platform manifests."""
    version = release_version(root)
    built = read_digest(out / f"{image.short}.build.json")
    manifests = platform_manifests(out, image.short, config.platforms)
    pinned = pinned_digest(root, image)
    verdict = "equals the pin" if built == pinned else "differs from the pin"
    lines = [
        f"### Image {image.short}: the build {verdict}",
        "",
        "| | Reference |",
        "| --- | --- |",
        f"| Built | `{image.name}:{version}@{built}` |",
        f"| Pinned | `{image.name}:{version}@{pinned}` |",
        *(f"| {platform} | `{digest}` |" for platform, digest in manifests.items()),
        "",
    ]
    return "\n".join(lines)


def _one_image(config: Config, name: str | None) -> OwnImage:
    for image in config.images:
        if name in (None, image.name, image.short):
            return image
    raise ImageError(f"no image named {name!r} in {CONFIG_PATH}")


def _run(args: argparse.Namespace, root: Path) -> int:
    if args.command == "check":
        problems = check(root)
        for problem in problems:
            print(problem, file=sys.stderr)
        print(f"check-images: {len(delivery_refs(root))} pinned images, {len(problems)} findings")
        return 1 if problems else 0
    if args.command == "version":
        print(release_version(root))
        return 0
    if args.command == "tag":
        if args.tag != f"v{release_version(root)}":
            raise ImageError(f"tag {args.tag!r} is not v{release_version(root)}")
        problems = release_problems(root)
        for problem in problems:
            print(problem, file=sys.stderr)
        if problems:
            print(
                "release-images: no release while an exception entry lacks the security"
                " officer's countersignature (docs/images.md)",
                file=sys.stderr,
            )
        return 1 if problems else 0
    config = load_config(root)
    if args.command in ("upstream", "core-list"):
        return (_upstream if args.command == "upstream" else _core_list)(root, config)
    if args.command == "refs":
        print("\n".join(foreign_refs(root, config) if args.foreign else delivery_refs(root)))
        return 0
    return _run_image(args, root, config, _one_image(config, args.image))


def _run_image(args: argparse.Namespace, root: Path, config: Config, image: OwnImage) -> int:
    if args.command == "pinned":
        print(pinned_digest(root, image))
    elif args.command == "built":
        digest = read_digest(Path(args.out) / f"{image.short}.build.json")
        print(f"{image.name}:{release_version(root)}@{digest}")
    elif args.command == "summary":
        print(build_summary(root, config, image, Path(args.out)))
    elif args.command == "verify-pin":
        digest = args.digest or read_digest(Path(args.out) / f"{image.short}.build.json")
        check_pin(root, image, digest)
        print(f"{image.name}:{release_version(root)}@{digest}")
    elif args.command == "packages":
        for line in check_packages(config, image, Path(args.out)):
            print(f"image-packages: {line}")
    elif args.command == "sign-ref":
        print(sign_ref(root, image, os.environ.get(PREFIX_VARIABLE, "")))
    elif args.command == "pin":
        digest = args.digest or read_digest(Path(args.out) / f"{image.short}.build.json")
        for path in pin(root, image, release_version(root), digest):
            print(f"pinned {path.relative_to(root)}")
    elif args.command == "push":
        prefix = checked_prefix(os.environ.get(PREFIX_VARIABLE, ""))
        digest = publish(root, config, image, out=Path(args.out), push=prefix)
        print(f"pushed {prefix}/{image.short}:{release_version(root)}@{digest}")
    else:
        digest = build(root, config, image, out=Path(args.out), push=None, no_cache=args.no_cache)
        print(f"{image.name}:{release_version(root)}@{digest}")
        if args.verify_pin:
            check_pin(root, image, digest)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "version"):
        sub.add_parser(name)
    sub.add_parser("tag", help="the release version; every exception entry signed").add_argument(
        "tag"
    )
    sub.add_parser("core-list", help="the newest core release accepts the pinned images")
    sub.add_parser("upstream", help="the tags of excepted third-party images still on the pin")
    sub.add_parser("refs").add_argument(
        "--foreign", action="store_true", help="only the images not built here; never empty"
    )
    for name in ("pinned", "sign-ref"):
        sub.add_parser(name).add_argument("--image")
    p_pin = sub.add_parser("pin")
    p_pin.add_argument("--image")
    p_pin.add_argument("--digest", help="default: the digest of the last build in --out")
    p_pin.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_build = sub.add_parser("build")
    p_build.add_argument("--image")
    p_build.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_build.add_argument("--no-cache", action="store_true")
    p_build.add_argument("--verify-pin", action="store_true")
    p_built = sub.add_parser("built", help="name:version@digest of the last build in --out")
    p_built.add_argument("--image")
    p_built.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_verify = sub.add_parser("verify-pin", help="the delivery pins the build record (or --digest)")
    p_verify.add_argument("--image")
    p_verify.add_argument("--digest", help="default: the digest of the last build in --out")
    p_verify.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_summary = sub.add_parser("summary", help="Markdown: built reference, pin, platform manifests")
    p_summary.add_argument("--image")
    p_summary.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_packages = sub.add_parser("packages", help="the Debian floors of images.toml")
    p_packages.add_argument("--image")
    p_packages.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_push = sub.add_parser("push", help=f"registry prefix from {PREFIX_VARIABLE}")
    p_push.add_argument("--image")
    p_push.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    try:
        return _run(parser.parse_args(argv), REPO_ROOT)
    except ImageError as exc:
        print(f"release-images: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
