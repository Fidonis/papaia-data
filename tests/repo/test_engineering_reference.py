"""The engineering reference carries the clean-room rules that OS-10 cites as evidence."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINEERING = ROOT / "docs" / "engineering.md"
REGISTER = ROOT / "docs" / "spec" / "anforderungen.md"


def _clean_room_section() -> str:
    text = ENGINEERING.read_text(encoding="utf-8")
    match = re.search(r"^### Clean room\n(.*?)(?=^#{2,3} )", text, re.MULTILINE | re.DOTALL)
    assert match, "docs/engineering.md has no 'Clean room' section"
    return " ".join(match.group(1).split())


def test_register_cites_engineering_reference_for_os10() -> None:
    rows = [
        line
        for line in REGISTER.read_text(encoding="utf-8").splitlines()
        if line.startswith("| OS-10 |")
    ]
    assert len(rows) == 1
    assert "docs/engineering.md" in rows[0]


def test_clean_room_forbids_access_not_only_use() -> None:
    section = _clean_room_section()
    assert "No access to the source material" in section
    assert "neither over the network nor locally" in section


def test_clean_room_requires_fetch_block_for_tools() -> None:
    section = _clean_room_section()
    assert re.search(
        r"Any tool that reads or writes code for this repository is configured so that it"
        r" cannot fetch the material in rule \d+\.",
        section,
    )


def test_fetch_block_points_at_the_access_rule() -> None:
    section = _clean_room_section()
    access = re.search(r"(\d+)\. \*\*No access to the source material", section)
    fetch = re.search(r"cannot fetch the material in rule (\d+)\.", section)
    assert access and fetch
    assert access.group(1) == fetch.group(1)
