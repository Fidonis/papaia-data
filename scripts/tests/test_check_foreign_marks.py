"""OS-11 / OS-12 / OS-22 acceptance: foreign notices and product names are found."""

from __future__ import annotations

import base64
from pathlib import PurePosixPath

import check_foreign_marks as cfm


def _d(value: str) -> str:
    return base64.b64decode(value).decode()


# Fixture markers are assembled at run time so that this file passes the check.
_SPDX = "SPDX-License-" + "Identifier:"
_COPY = "Copy" + "right (c)"
_KEY = "license" + "_key"


def test_every_blocked_name_is_found_in_text() -> None:
    for name in cfm._NAMES:
        assert cfm.check_text(PurePosixPath("docs/a.md"), f"works like {name.title()}\n")


def test_blocked_name_in_path() -> None:
    assert cfm.check_path(PurePosixPath(f"docs/{cfm._NAMES[0]}-notes.md"))


def test_colliding_name_found_but_own_name_passes() -> None:
    assert cfm.check_text(PurePosixPath("a.md"), _d("cGFwQUk=") + " studio\n")
    assert not cfm.check_text(PurePosixPath("a.md"), "papAIa Data and papaia-data\n")


def test_foreign_spdx_and_copyright() -> None:
    text = f"# {_SPDX} Apache-2.0\n# {_COPY} Someone Else\n"
    findings = cfm.check_text(PurePosixPath("packages/x.py"), text)
    assert any("SPDX" in f for f in findings)
    assert any("copyright" in f for f in findings)


def test_own_notice_passes() -> None:
    text = f"# {_SPDX} MIT\n# {_COPY} 2026 Fidonis GmbH\n"
    assert not cfm.check_text(PurePosixPath("packages/x.py"), text)


def test_notice_files_may_carry_foreign_notices() -> None:
    assert not cfm.check_text(PurePosixPath("THIRD_PARTY_LICENSES.md"), f"{_COPY} Other\n")


def test_enterprise_directory_and_key_code() -> None:
    assert cfm.check_path(PurePosixPath("packages/ee/x.py"))
    assert cfm.check_text(PurePosixPath("x.py"), f"{_KEY} = read()\n")
