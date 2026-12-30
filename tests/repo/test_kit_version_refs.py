"""Only the published kit 0.1.0 is named in the repository (PLT-37, one kit in the suite).

Kit 0.1.0 is the kit's first public release. The internal milestone numbers
(the later patches of 0.1 and the 0.2 series up to its fifth patch) never
became a release. No tracked file outside a CHANGELOG.md may name them, so a
public reader and the suite check see one kit version and every referenced
artefact exists. The internal artefact that carried the number 0.1.0 has
other bytes; tests/repo/test_kit_lock.py pins commit and digests of the
release record, so a lock that names it fails there.

Two scans over every tracked text file, this one included (it builds the
numbers it looks for instead of writing them):

- a kit reference (`papaia-kit`, `papaia_kit`, `@papaia/kit`, `/_kit/`,
  "kit" followed by a version) carries version 0.1.0 and nothing else;
- no internal number appears at all, also not as a series (`0.<minor>.x`) or
  with `_` or `-` as separator. Third-party lock files are skipped, they name
  versions of other packages. The allow-list holds exact values of other
  products, by path.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parents[2]
KIT = "0.1.0"

_VERSION = r"v?(\d+\.\d+\.\d+|\d+\.\d+\.x)"
# A version bound to the kit's name, path or package.
KIT_REFERENCE = re.compile(
    r"(?:papaia[-_ ]kit(?:==|\s*\|\s*|[-_/ =@]|\s+version\s+)|@papaia/kit@|/_kit/|\bkit\s+)"
    + _VERSION,
    re.IGNORECASE,
)
# The internal milestone numbers and their series.
# Also with `_` or `-` as separator, as in a test or branch name.
INTERNAL = re.compile(r"(?<![\d.])v?0([._-])(?:1\1(?:[1-9]\d*|x)|2\1(?:[0-4]|x))(?![\d]|[._-]\d)")


def _v(minor: int, patch: int | str, sep: str = ".", major: int = 0) -> str:
    """A version other than the kit's, built so that this file does not name one."""
    return sep.join((str(major), str(minor), str(patch)))


# Lock files of third-party packages: their versions are not kit versions.
LOCK_FILES = {"uv.lock", "package-lock.json"}
# Kit references to a version that never exists, by path and exact value:
# the console must answer 404 for them.
KIT_ALLOWED: dict[str, tuple[str, ...]] = {
    "apps/data/tests/test_ui_shell.py": (f'"/_kit/{_v(0, 1)}/css/papaia-kit.css",',),
}
# The version of papaia Data itself, which passes through the same numbers.
_INIT = "apps/data/src/papaia_data/__init__.py"
_OWN = re.search(r'^__version__ = "([^"]+)"$', (ROOT / _INIT).read_text("utf-8"), re.M)
assert _OWN is not None
OWN = _OWN.group(1)
# Exact values of papaia Data and of other products, by path (not kit versions).
ALLOWED: dict[str, tuple[str, ...]] = {
    _INIT: (f'__version__ = "{OWN}"',),
    "apps/data/pyproject.toml": (f'\nversion = "{OWN}"\n',),
    "deploy/papaia-addon/.env.example": (f"/papaia-data:{OWN}@sha256:",),
    "deploy/papaia-addon/docker-compose.yml": (f"/papaia-data:{OWN}@sha256:",),
    "deploy/papaia-addon/papaia-app.yaml": (
        f"\nversion: {OWN}\n",
        f'\n    version: "{OWN}"\n',
    ),
    "docs/bestandsaufnahme-nachbarn.md": (
        f"`papaia-studio` ({_v(2, 0)})",
        f"`papaia-studio-core` {_v(2, 0)}",
    ),
}


def _tracked() -> list[PurePosixPath]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True
    ).stdout
    return sorted(PurePosixPath(os.fsdecode(p)) for p in out.split(b"\0") if p)


def _text(path: PurePosixPath) -> str | None:
    full = ROOT / path
    if not full.is_file():
        return None
    data = full.read_bytes()
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _scanned() -> list[tuple[PurePosixPath, str]]:
    files = []
    for path in _tracked():
        if path.name == "CHANGELOG.md":
            continue
        text = _text(path)
        if text is not None:
            files.append((path, text))
    return files


def kit_versions(text: str, path: PurePosixPath | None = None) -> set[str]:
    for allowed in KIT_ALLOWED.get(path.as_posix() if path else "", ()):
        text = text.replace(allowed, "")
    return {m.group(1) for m in KIT_REFERENCE.finditer(text)}


def internal_numbers(path: PurePosixPath, text: str) -> list[str]:
    for allowed in ALLOWED.get(path.as_posix(), ()):
        text = text.replace(allowed, "")
    return [m.group(0) for m in INTERNAL.finditer(text)]


@pytest.mark.parametrize(
    ("text", "versions"),
    [
        (
            f'papaia-kit = {{ path = "vendor/papaia-kit/{_v(2, 2)}/papaia_kit-{_v(2, 2)}.whl" }}',
            {_v(2, 2)},
        ),
        (f'"papaia-kit=={_v(2, 4)}",', {_v(2, 4)}),
        (f"| papaia-kit | {_v(1, 3)} | MIT |", {_v(1, 3)}),
        (f'<link href="/_kit/{_v(2, 1)}/css/papaia-kit.css">', {_v(2, 1)}),
        (f"Kit {_v(2, 'x')} in Data", {_v(2, "x")}),
        (f"`@papaia/kit@{_v(2, 0)}`", {_v(2, 0)}),
        (f"`@papaia/kit@{_v(4, 0, major=1)}`", {_v(4, 0, major=1)}),
        ("papaia-kit-0.1.0.tgz and papaia_kit-0.1.0-py3-none-any.whl", {"0.1.0"}),
        ("python 3.12.16, playwright-core 1.65.1", set()),
    ],
)
def test_kit_reference_pattern(text: str, versions: set[str]) -> None:
    assert kit_versions(text) == versions


@pytest.mark.parametrize(
    ("text", "found"),
    [
        (f"internal {_v(1, 1)} and {_v(2, 4)}", [_v(1, 1), _v(2, 4)]),
        (f"v{_v(1, 5)} / {_v(2, 'x')} / {_v(1, 'x')}", ["v" + _v(1, 5), _v(2, "x"), _v(1, "x")]),
        (
            f"def test_runs_kit_{_v(2, 2, '_')}(), vendor-kit-{_v(2, 4, '-')}",
            [_v(2, 2, "_"), _v(2, 4, "-")],
        ),
        (f"10.0.1.1 192.0.2.1 0.2.5 0.1.0 0.17.5 1.0.1.2 0.1.0-rc.1 3.{_v(2, 4)} 0.1_2", []),
    ],
)
def test_internal_number_pattern(text: str, found: list[str]) -> None:
    assert internal_numbers(PurePosixPath("x.md"), text) == found


def test_allowed_values_are_exact_and_still_needed() -> None:
    files = dict(_scanned())
    for path, values in {**ALLOWED, **KIT_ALLOWED}.items():
        text = files[PurePosixPath(path)]
        for value in values:
            assert value in text, f"{path}: allow-list value {value!r} is gone, drop it"
    # Only the exact value is allowed, not the number elsewhere in the file.
    doc = PurePosixPath("docs/bestandsaufnahme-nachbarn.md")
    assert internal_numbers(doc, f"Studio {_v(2, 0)}") == [_v(2, 0)]
    project = PurePosixPath("apps/data/pyproject.toml")
    assert internal_numbers(project, f'"papaia-kit=={_v(1, 1)}",') == [_v(1, 1)]
    shell = PurePosixPath("apps/data/tests/test_ui_shell.py")
    assert kit_versions(f'"/_kit/{_v(0, 1)}/js/shell.js",', shell) == {_v(0, 1)}


def test_every_kit_reference_names_0_1_0() -> None:
    wrong = {}
    for path, text in _scanned():
        versions = kit_versions(text, path) - {KIT}
        if versions:
            wrong[path.as_posix()] = sorted(versions)
    assert wrong == {}, f"files name a kit version other than {KIT}: {wrong}"


def test_no_file_names_an_internal_kit_number() -> None:
    wrong = {}
    for path, text in _scanned():
        if path.name in LOCK_FILES:
            continue
        found = internal_numbers(path, text)
        if found:
            wrong[path.as_posix()] = sorted(set(found))
    assert wrong == {}, f"files name internal kit numbers: {wrong}"


def test_no_path_names_another_kit_version() -> None:
    paths = [p.as_posix() for p in _tracked()]
    assert [
        p for p in paths if kit_versions(p) - {KIT} or internal_numbers(PurePosixPath(p), p)
    ] == []


# The superseded build of kit 0.1.0: its commit and the digests of its wheel
# and npm package (short forms, built so that this file does not name them).
SUPERSEDED = ("0ce" + "4127", "6ce3" + "8707", "4925" + "ab93")


def test_no_file_names_the_superseded_build_of_0_1_0() -> None:
    wrong = {}
    for path, text in _scanned():
        found = [s for s in SUPERSEDED if s in text]
        if found:
            wrong[path.as_posix()] = found
    assert wrong == {}, f"files name the superseded kit build: {wrong}"


def test_kit_in_the_lock_files_is_0_1_0() -> None:
    # The lock files are skipped by the number scan; the kit entry is checked here.
    uv_lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    entry = re.search(r'name = "papaia-kit"\nversion = "([^"]+)"', uv_lock)
    assert entry is not None
    assert entry.group(1) == KIT
