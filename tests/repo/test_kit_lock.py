"""The vendored papaia-kit: kit.lock, the folder, pyproject.toml and uv.lock name 0.6.0.

Data binds the files of the kit's GitHub release v0.6.0 (MIT): the release
build of the tagged kit commit below. The check pins version, commit, source
date and digests, so that no other build passes for this release. The wheel is
the Python package of the kit, the npm package next to it carries the kit's
browser tools (`pk-conform`) for the design check. Both are the kit's own
reproducible release build of the commit in kit.lock, copied unchanged; their
digests are those of the release record and are pinned in kit.lock and in
vendor/papaia-kit/js/kit-js.lock.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import io
import json
import re
import tarfile
import tomllib
import zipfile
from importlib.resources import files
from pathlib import Path
from typing import Any

import papaia_kit
import yaml

ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT / "vendor" / "papaia-kit"
VERSION = "0.6.0"
# Release build record of the kit release v0.6.0: commit, SOURCE_DATE_EPOCH
# (commit time) and the SHA-256 of the wheel and of the npm package, as the
# SHA256SUMS and the kit.lock of the release name them.
COMMIT = "a4323c74623e9545e0b014f4bb838183bb75cb4e"
SOURCE_DATE_EPOCH = 1798395509
WHEEL_SHA256 = "183be0ffb13ba4c50b887849581d8ade1d00d1068fd4df0b9d6cce7688bf282b"
NPM_SHA256 = "1bfccdf85206eee56368dba2475e4a649e94142bec5ab40403c92641a1f54d1e"


def _toml(name: str) -> dict[str, Any]:
    return tomllib.loads((ROOT / name).read_text(encoding="utf-8"))


def test_kit_lock_matches_wheel_pyproject_and_uv_lock() -> None:
    lock = _toml("kit.lock")
    assert len(lock["commit"]) == 40
    [entry] = lock["files"]
    wheel = ROOT / entry["path"]
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == entry["sha256"]

    project = _toml("pyproject.toml")
    assert f"papaia-kit=={lock['version']}" in project["dependency-groups"]["dev"]
    assert project["tool"]["uv"]["sources"]["papaia-kit"] == {"path": entry["path"]}
    service = _toml("apps/data/pyproject.toml")
    assert f"papaia-kit=={lock['version']}" in service["project"]["dependencies"]

    [package] = [p for p in _toml("uv.lock")["package"] if p["name"] == "papaia-kit"]
    assert package["version"] == lock["version"]
    assert package["source"] == {"path": entry["path"]}
    assert [w["hash"] for w in package["wheels"]] == [f"sha256:{entry['sha256']}"]


def test_vendored_kit_is_the_release_0_6_0_and_no_other_folder_stays() -> None:
    lock = _toml("kit.lock")
    assert lock["version"] == VERSION
    assert lock["commit"] == COMMIT
    assert lock["source_date_epoch"] == SOURCE_DATE_EPOCH
    [entry] = lock["files"]
    assert entry["path"] == f"vendor/papaia-kit/{VERSION}/papaia_kit-{VERSION}-py3-none-any.whl"
    assert entry["sha256"] == WHEEL_SHA256
    assert sorted(p.name for p in VENDOR.iterdir()) == [VERSION, "js"]
    assert sorted(p.relative_to(ROOT).as_posix() for p in VENDOR.rglob("*.whl")) == [entry["path"]]
    assert papaia_kit.__version__ == VERSION


def test_installed_kit_is_the_mit_release() -> None:
    # The kit is MIT and ships no NOTICE file.
    wheel = ROOT / "vendor" / "papaia-kit" / VERSION / f"papaia_kit-{VERSION}-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        meta = archive.read(f"papaia_kit-{VERSION}.dist-info/METADATA").decode("utf-8")
        names = archive.namelist()
    assert f"Version: {VERSION}" in meta.splitlines()
    assert "License-Expression: MIT" in meta.splitlines()
    assert not [n for n in names if n.rsplit("/", 1)[-1] == "NOTICE"]
    assert importlib.metadata.metadata("papaia-kit")["License-Expression"] == "MIT"


def test_kit_js_lock_names_the_npm_package_with_its_digest() -> None:
    # `npm pack` of the kit's js/ folder at the commit of kit.lock, the kit's
    # LICENSE copied in first; scripts/design-tools.sh checks the digest.
    kit = _toml("kit.lock")
    lock = tomllib.loads((VENDOR / "js" / "kit-js.lock").read_text(encoding="utf-8"))
    assert lock["version"] == kit["version"]
    assert lock["commit"] == kit["commit"] == COMMIT
    [entry] = lock["files"]
    assert entry["path"] == f"vendor/papaia-kit/js/papaia-kit-{VERSION}.tgz"
    assert sorted(p.relative_to(ROOT).as_posix() for p in VENDOR.rglob("*.tgz")) == [entry["path"]]
    assert entry["sha256"] == NPM_SHA256
    data = (ROOT / entry["path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == entry["sha256"]

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        names = set(tar.getnames())
        manifest = tar.extractfile("package/package.json")
        assert manifest is not None
        package = json.loads(manifest.read())
    assert package["name"] == "@papaia/kit"
    assert package["version"] == VERSION
    assert package["license"] == "MIT"
    assert {"package/LICENSE", "package/bin/pk-conform.ts", "package/bin/pk-audit.ts"} <= names
    assert all(name.startswith("package/") for name in names)


def test_design_tools_pin_the_peers_of_the_kit() -> None:
    # playwright-core and axe-core in the versions of the kit's contract/specimen.yaml,
    # locked with their integrity in scripts/design/package-lock.json.
    contract = files("papaia_kit") / "_data" / "contract"
    specimen = yaml.safe_load((contract / "specimen.yaml").read_text(encoding="utf-8"))
    design = ROOT / "scripts" / "design"
    tools = json.loads((design / "package.json").read_text(encoding="utf-8"))
    assert tools["private"] is True
    assert tools["dependencies"] == {
        "axe-core": specimen["tools"]["axe_core"],
        "playwright-core": specimen["tools"]["playwright"],
    }
    locked = json.loads((design / "package-lock.json").read_text(encoding="utf-8"))
    assert locked["lockfileVersion"] == 3
    for name, pinned in tools["dependencies"].items():
        entry = locked["packages"][f"node_modules/{name}"]
        assert entry["version"] == pinned
        assert entry["integrity"].startswith("sha512-")
        assert entry["resolved"].startswith("https://registry.npmjs.org/")


def test_changelog_records_the_kit_release() -> None:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    sections = re.split(r"^## ", changelog, flags=re.M)[1:]
    # The newest section that names the kit: the release of Data that took it.
    section = next(s for s in sections if f"papaia-kit {VERSION}" in s)
    assert COMMIT[:7] in section
    assert f"GitHub release v{VERSION}" in section
