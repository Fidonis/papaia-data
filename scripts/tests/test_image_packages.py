"""Fixed Debian packages of the image (DAT-30-A3, PLT-36-A4).

`deploy/images/images.toml` names, per Debian package, the lowest version that
carries the fix of a high or critical finding (`[[package]]`).
`make image-packages` reads the CycloneDX lists of `make image-sbom` and fails
when the image of either platform carries an older version or lacks the
package. An `apt-get install` of the Containerfile installs exact versions
only, with the signature checks of apt on, and each such version is one of
these floors. The cases below feed the check with lists and Containerfiles;
the last block holds the tree to it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

import release_images as ri

ROOT = Path(__file__).resolve().parents[2]
CONTAINERFILE = "deploy/images/data/Containerfile"
OWN = "ghcr.io/fidonis/papaia-data"
INPUTS = ("pyproject.toml", "uv.lock", "apps/data/pyproject.toml", "apps/data/src")
DIGEST = "sha256:" + "a" * 64
ZSTD = "1.5.7+dfsg-1+deb13u1"
ZLIB = "1:1.3.dfsg+really1.3.1-1+deb13u1"
FLOORS = (
    ri.Floor("libzstd1", ZSTD, "CVE-2026-124851"),
    ri.Floor("zlib1g", ZLIB, "CVE-2026-85091"),
)


def _component(name: str, version: str, arch: str) -> dict[str, str]:
    epoch, _, rest = version.rpartition(":")
    purl_version = rest.replace("+", "%2B")
    qualifiers = f"arch={arch}&distro=debian-13.7" + (f"&epoch={epoch}" if epoch else "")
    purl = f"pkg:deb/debian/{name}@{purl_version}?{qualifiers}"
    return {"type": "library", "name": name, "version": version, "purl": purl, "bom-ref": purl}


def _sbom(arch: str, **versions: str) -> dict[str, Any]:
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "components": [_component(name, version, arch) for name, version in versions.items()],
    }


# --- Debian version order ----------------------------------------------------------


@pytest.mark.parametrize(
    ("low", "high"),
    [
        ("1.5.7+dfsg-1", ZSTD),
        ("1:1.3.dfsg+really1.3.1-1+b1", ZLIB),
        ("1.3.dfsg+really1.3.1-1+deb13u9", ZLIB),  # the epoch outranks everything else
        ("1.0~rc1-1", "1.0-1"),  # a tilde sorts before the end
        ("1.0-1", "1.0a-1"),  # the end sorts before a letter
        ("1.0a-1", "1.0+-1"),  # a letter sorts before any other sign
        ("1.9-1", "1.10-1"),  # digits compare as numbers
        ("1.0", "1.0-1"),  # no revision counts as revision 0
        ("2.0-1+deb13u1", "2.0-1+deb13u2"),
    ],
)
def test_debian_versions_follow_the_order_of_dpkg(low: str, high: str) -> None:
    assert ri.compare_debian_versions(low, high) < 0
    assert ri.compare_debian_versions(high, low) > 0
    assert ri.compare_debian_versions(high, high) == 0


def test_equal_versions_in_another_spelling_are_equal() -> None:
    assert ri.compare_debian_versions("0:1.0-01", "1.0-1") == 0


@pytest.mark.parametrize(
    "version",
    ["", "x:1.0", "1.0 -1", "-1", "1.0-", ":1.0", "a1.0", "1.0/1", "1" * 300],
)
def test_a_malformed_version_is_refused(version: str) -> None:
    with pytest.raises(ri.ImageError):
        ri.compare_debian_versions(version, "1.0")


# --- the lists of the image ----------------------------------------------------------


def test_fixed_packages_on_the_platform_pass() -> None:
    sbom = _sbom("arm64", libzstd1=ZSTD, zlib1g=ZLIB, libc6="2.41-12")
    assert ri.package_problems(sbom, "arm64", FLOORS) == []


def test_a_later_version_passes() -> None:
    sbom = _sbom("amd64", libzstd1="1.5.7+dfsg-1+deb13u2", zlib1g="1:1.3.dfsg+really1.3.2-1")
    assert ri.package_problems(sbom, "amd64", FLOORS) == []


def test_the_versions_of_the_base_fail_and_name_the_finding() -> None:
    sbom = _sbom("amd64", libzstd1="1.5.7+dfsg-1", zlib1g="1:1.3.dfsg+really1.3.1-1+b1")
    problems = "\n".join(ri.package_problems(sbom, "amd64", FLOORS))
    assert "libzstd1 1.5.7+dfsg-1 is older than 1.5.7+dfsg-1+deb13u1 (CVE-2026-124851)" in problems
    assert "zlib1g 1:1.3.dfsg+really1.3.1-1+b1 is older than" in problems
    assert "CVE-2026-85091" in problems


def test_a_missing_package_fails_instead_of_passing_unseen() -> None:
    problems = ri.package_problems(_sbom("amd64", libzstd1=ZSTD), "amd64", FLOORS)
    assert problems == ["zlib1g: not in the list of linux/amd64"]


def test_the_package_of_another_platform_does_not_count() -> None:
    sbom = _sbom("amd64", libzstd1=ZSTD, zlib1g=ZLIB)
    problems = ri.package_problems(sbom, "arm64", FLOORS)
    assert problems == [
        "libzstd1: not in the list of linux/arm64",
        "zlib1g: not in the list of linux/arm64",
    ]


def test_entries_without_a_platform_or_shape_do_not_count() -> None:
    sbom = _sbom("amd64", libzstd1=ZSTD)
    sbom["components"] += ["zlib1g", {"version": ZLIB, "purl": f"pkg:deb/debian/zlib1g@{ZLIB}"}]
    assert ri.package_problems(sbom, "amd64", FLOORS) == ["zlib1g: not in the list of linux/amd64"]


def test_one_old_copy_among_several_fails() -> None:
    sbom = _sbom("amd64", libzstd1=ZSTD, zlib1g=ZLIB)
    sbom["components"].append(_component("libzstd1", "1.5.7+dfsg-1", "amd64"))
    problems = ri.package_problems(sbom, "amd64", FLOORS)
    assert problems == [
        "libzstd1 1.5.7+dfsg-1 is older than 1.5.7+dfsg-1+deb13u1 (CVE-2026-124851)"
    ]


def test_a_package_of_another_ecosystem_with_the_same_name_does_not_count() -> None:
    sbom = _sbom("amd64", libzstd1=ZSTD)
    sbom["components"].append({"name": "zlib1g", "version": "9.9", "purl": "pkg:pypi/zlib1g@9.9"})
    assert ri.package_problems(sbom, "amd64", FLOORS) == ["zlib1g: not in the list of linux/amd64"]


@pytest.mark.parametrize(
    "sbom",
    [
        None,
        [],
        {"components": "x"},
        {"components": [{"name": "zlib1g", "purl": "pkg:deb/debian/zlib1g@1.0?arch=amd64"}]},
        {"components": [{"version": 1, "purl": "pkg:deb/debian/zlib1g@1?arch=amd64"}]},
        {"components": [{"version": "1:", "purl": "pkg:deb/debian/zlib1g@1?arch=amd64"}]},
    ],
)
def test_a_broken_list_is_refused(sbom: object) -> None:
    with pytest.raises(ri.ImageError):
        ri.package_problems(sbom, "amd64", FLOORS[1:])


def test_the_check_reads_the_list_of_every_platform(tmp_path: Path) -> None:
    config = ri.Config(
        platforms=("linux/amd64", "linux/arm64"),
        images=(ri.OwnImage(OWN, "PAPAIA_DATA_IMAGE", CONTAINERFILE, "service", INPUTS),),
        deviations=(),
        floors=FLOORS,
    )
    image = config.images[0]
    for arch in ("amd64", "arm64"):
        sbom = _sbom(arch, libzstd1=ZSTD, zlib1g=ZLIB)
        (tmp_path / f"papaia-data.{arch}.cdx.json").write_text(json.dumps(sbom), encoding="utf-8")
    lines = ri.check_packages(config, image, tmp_path)
    assert f"papaia-data linux/arm64: libzstd1 {ZSTD} (floor {ZSTD})" in lines
    assert f"papaia-data linux/amd64: zlib1g {ZLIB} (floor {ZLIB})" in lines
    old = _sbom("arm64", libzstd1="1.5.7+dfsg-1", zlib1g=ZLIB)
    (tmp_path / "papaia-data.arm64.cdx.json").write_text(json.dumps(old), encoding="utf-8")
    with pytest.raises(ri.ImageError, match="linux/arm64: libzstd1 1.5.7"):
        ri.check_packages(config, image, tmp_path)
    (tmp_path / "papaia-data.arm64.cdx.json").unlink()
    with pytest.raises(ri.ImageError, match="make image-sbom"):
        ri.check_packages(config, image, tmp_path)


def test_the_command_fails_on_an_old_package(tmp_path: Path, capsys: Any) -> None:
    for arch in ("amd64", "arm64"):
        sbom = _sbom(arch, libzstd1="1.5.7+dfsg-1", zlib1g=ZLIB)
        (tmp_path / f"papaia-data.{arch}.cdx.json").write_text(json.dumps(sbom), encoding="utf-8")
    assert ri.main(["packages", "--out", str(tmp_path)]) == 2
    assert "CVE-2026-124851" in capsys.readouterr().err


# --- the floors of the configuration -------------------------------------------------

IMAGES_TOML = """\
version = 1
platforms = ["linux/amd64"]

[[image]]
name = "ghcr.io/fidonis/papaia-data"
variable = "PAPAIA_DATA_IMAGE"
dockerfile = "deploy/images/data/Containerfile"
target = "service"
inputs = ["pyproject.toml"]
"""


def _load(tmp_path: Path, packages: str) -> ri.Config:
    (tmp_path / "deploy" / "images" / "data").mkdir(parents=True)
    (tmp_path / CONTAINERFILE).write_text("FROM scratch AS service\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / ri.CONFIG_PATH).write_text(IMAGES_TOML + packages, encoding="utf-8")
    return ri.load_config(tmp_path)


def test_floors_are_read_from_the_configuration(tmp_path: Path) -> None:
    config = _load(
        tmp_path,
        f'[[package]]\nname = "libzstd1"\nminimum = "{ZSTD}"\nfinding = "CVE-2026-124851"\n',
    )
    assert config.floors == (FLOORS[0],)


@pytest.mark.parametrize(
    "packages",
    [
        '[[package]]\nname = "libzstd1"\nminimum = "1.5.7"\n',
        '[[package]]\nname = "libzstd1"\nminimum = "1.5.7"\nfinding = "CVE-1"\nextra = "x"\n',
        '[[package]]\nname = "Lib Zstd"\nminimum = "1.5.7"\nfinding = "CVE-2026-1"\n',
        '[[package]]\nname = "libzstd1"\nminimum = "x:1"\nfinding = "CVE-2026-1"\n',
        '[[package]]\nname = "libzstd1"\nminimum = "1.5.7"\nfinding = "nothing"\n',
        '[[package]]\nname = "libzstd1"\nminimum = "1.5.7"\nfinding = "CVE-2026-1"\n' * 2,
    ],
)
def test_a_malformed_floor_is_refused(tmp_path: Path, packages: str) -> None:
    with pytest.raises(ri.ImageError):
        _load(tmp_path, packages)


# --- apt in the Containerfile --------------------------------------------------------

APT = (
    "RUN apt-get update \\\n"
    "    && apt-get install --yes --no-install-recommends --only-upgrade \\\n"
    f"        libzstd1={ZSTD} zlib1g={ZLIB} \\\n"
    "    && rm -rf /var/lib/apt/lists/*\n"
)
CONTAINER = f"""\
FROM python:3.12.16-slim-trixie@{DIGEST} AS service
ARG VERSION=0.0.0
LABEL org.opencontainers.image.version="${{VERSION}}"
{APT}USER 10001:10001
"""


def _containerfile(tmp_path: Path, text: str) -> str:
    path = tmp_path / CONTAINERFILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    image = ri.OwnImage(OWN, "PAPAIA_DATA_IMAGE", CONTAINERFILE, "service", INPUTS)
    return "\n".join(ri.dockerfile_problems(tmp_path, image))


def test_exact_versions_with_signature_checks_pass(tmp_path: Path) -> None:
    assert _containerfile(tmp_path, CONTAINER) == ""


@pytest.mark.parametrize(
    ("old", "new", "word"),
    [
        (f"libzstd1={ZSTD}", "libzstd1", "exact version"),
        (f"zlib1g={ZLIB}", f"zlib1g={ZLIB} curl", "exact version"),
        (f"libzstd1={ZSTD}", "libzstd1=x:1", "exact version"),
        ("--no-install-recommends ", "", "--no-install-recommends"),
        ("--yes ", "--yes --allow-unauthenticated ", "signature"),
        ("apt-get update", "apt-get update --allow-insecure-repositories", "signature"),
        ("apt-get update", "apt-get -o Acquire::AllowInsecureRepositories=1 update", "signature"),
        (
            "apt-get update",
            "echo 'deb [trusted=yes] http://x/ y z' > /l && apt-get update",
            "signature",
        ),
        ("--yes ", "--yes --allow-downgrades ", "downgrade"),
        ("    && rm -rf /var/lib/apt/lists/*\n", "", "/var/lib/apt/lists"),
        ("apt-get update \\\n    && ", "apt-get update && apt-get upgrade --yes && ", "upgrade"),
        ("apt-get install", "apt install", "apt-get install"),
    ],
)
def test_an_open_apt_step_is_refused(tmp_path: Path, old: str, new: str, word: str) -> None:
    assert old in CONTAINER
    assert word in _containerfile(tmp_path, CONTAINER.replace(old, new))


# --- the tree --------------------------------------------------------------------------


def _apt_pins(text: str) -> dict[str, str]:
    joined = re.sub(r"\\\n", " ", text)
    return dict(re.findall(r"\s([a-z0-9][a-z0-9+.-]+)=([0-9][^\s]*)", joined))


def test_the_tree_holds_the_floors_of_both_findings() -> None:
    config = ri.load_config(ROOT)
    floors = {floor.name: floor for floor in config.floors}
    assert floors["libzstd1"].minimum == ZSTD
    assert floors["libzstd1"].finding == "CVE-2026-124851"
    assert floors["zlib1g"].minimum == ZLIB
    assert floors["zlib1g"].finding == "CVE-2026-85091"


def test_the_tree_holds_the_floors_of_the_openssl_fix() -> None:
    # DSA-6682-1: CVE-2026-107494 and CVE-2026-124709, one fixed version for all three.
    floors = {floor.name: floor for floor in ri.load_config(ROOT).floors}
    for name in ("libssl3t64", "openssl", "openssl-provider-legacy"):
        assert floors[name].minimum == "3.5.10-1~deb13u1", name
        assert floors[name].finding == "DSA-6682-1", name


def test_the_tree_holds_the_floors_of_the_libc_and_login_fixes() -> None:
    floors = {floor.name: floor for floor in ri.load_config(ROOT).floors}
    for name in ("libc6", "libc-bin"):
        assert floors[name].minimum == "2.41-12+deb13u6", name
        assert floors[name].finding == "CVE-2026-136270", name
    for name in ("passwd", "login.defs"):
        assert floors[name].minimum == "1:4.17.5-0+deb13u1", name
        assert floors[name].finding == "CVE-2026-150246", name


def test_every_package_the_containerfile_installs_is_a_floor_in_that_version() -> None:
    config = ri.load_config(ROOT)
    floors = {floor.name: floor.minimum for floor in config.floors}
    text = (ROOT / CONTAINERFILE).read_text(encoding="utf-8")
    pins = _apt_pins(text)
    for name, version in pins.items():
        assert floors.get(name) == version, name


def test_the_package_check_runs_after_the_lists_in_make_and_in_the_workflow() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = re.search(r"^image-packages:.*\n((?:\t.*\n)+)", makefile, re.M)
    assert recipe is not None
    assert "$(IMAGES) packages --out $(IMAGE_OUT)" in recipe[1]
    workflow = (ROOT / ".github" / "workflows" / "images.yml").read_text(encoding="utf-8")
    images_job = workflow.split("\n  release:")[0]
    assert images_job.index("make image-sbom") < images_job.index("make image-packages")
    release_job = workflow.split("\n  release:")[1]
    assert "make image-sbom image-packages image-scan" in release_job
