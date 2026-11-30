"""Foreign notices and names of other products (OS-01, OS-11, OS-12, OS-22).

Scans every file git would version (tracked plus new, not ignored) and its path
for:

* names of other analytics, dashboard, automated-modelling and data-science
  products, and of a product whose name collides with the platform's (OS-12);
  the list is the minimum taken from the specification and is extended by the
  block list of foreign product language once it exists (docs/glossary.md);
* foreign copyright notices and non-MIT SPDX identifiers outside the files that
  are meant to carry them (OS-01, OS-22: no copied Apache-2.0 headers);
* "enterprise" directories (``ee``) and ``.ee.`` file names, license-key code
  (OS-01: no code that switches functions by license).

Names are stored base64-encoded so that this file does not match itself and
does not name them in clear text.

Usage: uv run python scripts/check_foreign_marks.py [--root DIR]
"""

from __future__ import annotations

import argparse
import base64
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent

_NAMES_B64 = (
    "bWV0YWJhc2U=",
    "Z3JhZmFuYQ==",
    "cHljYXJldA==",
    "c29kYS1jb3Jl",
    "dGFicGZu",
    "ZmxhbWw=",
    "YXV0b2dsdW9u",
    "ZGF0YXRlZ3k=",
)
_NAMES = tuple(base64.b64decode(n).decode("utf-8") for n in _NAMES_B64)
_NAME_RE = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(re.escape(n) for n in _NAMES) + r")(?![a-z0-9])",
    re.IGNORECASE,
)
# The colliding name differs from the platform's internal name by its last letter;
# the platform's own spelling must keep passing.
_COLLIDING = base64.b64decode("cGFwYWk=").decode("utf-8")
_COLLIDING_RE = re.compile(r"(?<![a-z0-9])" + _COLLIDING + r"(?![a-z0-9])", re.IGNORECASE)

_COPYRIGHT_RE = re.compile(r"copyright\s*(?:\(c\)|©)", re.IGNORECASE)
_SPDX_RE = re.compile(r"SPDX-License-Identifier:\s*(\S+)")
_LICENSE_KEY_RE = re.compile(r"license[_-]?key", re.IGNORECASE)

# Files that are meant to carry third-party notices.
_NOTICE_FILES = {"LICENSE", "THIRD_PARTY_LICENSES.md", "NOTICE"}
_SELF = PurePosixPath("scripts/check_foreign_marks.py")
# Lock files carry upstream metadata verbatim; their package names are checked
# by the license check instead.
_SKIP_SUFFIXES = {".lock"}
_SKIP_NAMES = {"package-lock.json"}


def tracked_files(root: Path) -> list[PurePosixPath]:
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    return [PurePosixPath(p) for p in out.split("\0") if p]


def check_path(path: PurePosixPath) -> list[str]:
    findings = []
    if "ee" in path.parts[:-1]:
        findings.append("enterprise directory 'ee'")
    if ".ee." in path.name:
        findings.append("'.ee.' file name")
    if _NAME_RE.search(str(path)) or _COLLIDING_RE.search(str(path)):
        findings.append("blocked product name in path")
    return findings


def check_text(path: PurePosixPath, text: str) -> list[str]:
    findings = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if _NAME_RE.search(line) or _COLLIDING_RE.search(line):
            findings.append(f"blocked product name (line {lineno})")
        if path.name in _NOTICE_FILES:
            continue
        if _COPYRIGHT_RE.search(line) and "fidonis" not in line.lower():
            findings.append(f"foreign copyright notice (line {lineno})")
        spdx = _SPDX_RE.search(line)
        if spdx and spdx.group(1) != "MIT":
            findings.append(f"foreign SPDX identifier {spdx.group(1)} (line {lineno})")
        if _LICENSE_KEY_RE.search(line):
            findings.append(f"license-key code (line {lineno})")
    return findings


def scan(root: Path) -> list[str]:
    report = []
    for rel in tracked_files(root):
        if rel == _SELF:
            continue
        findings = check_path(rel)
        file = root / rel
        if file.is_file() and rel.suffix not in _SKIP_SUFFIXES and rel.name not in _SKIP_NAMES:
            try:
                text = file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = ""
            findings += check_text(rel, text)
        report += [f"  {rel}: {f}" for f in findings]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OS-11/OS-12 foreign marks check")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    report = scan(args.root)
    if report:
        print("Foreign marks check failed (OS-11, OS-12):", file=sys.stderr)
        print("\n".join(report), file=sys.stderr)
        return 1
    print("check-foreign-marks: no foreign notices or blocked product names.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
