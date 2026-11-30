"""Root-level Markdown allowlist (PLT-55, repository discipline before publication)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

import check_root_markdown as crm

REPO_ROOT = Path(__file__).resolve().parents[2]
_ALLOWED = (
    "AGENTS.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "README.md",
    "SECURITY.md",
    "THIRD_PARTY_LICENSES.md",
    "TRADEMARK.md",
)


def _git_repo(tmp_path: Path, *files: str) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in files:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# x\n", encoding="utf-8")
    return tmp_path


def test_this_repository_passes() -> None:
    assert crm.main(["--root", str(REPO_ROOT)]) == 0


def test_allowed_files_pass(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, *_ALLOWED, "LICENSE", "docs/notes.md", "docs/sub/x.markdown")
    assert crm.scan(root) == []
    assert crm.main(["--root", str(root)]) == 0


def test_seeded_extra_root_markdown_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _git_repo(tmp_path, *_ALLOWED, "NOTES.md")
    assert crm.scan(root) == ["NOTES.md"]
    assert crm.main(["--root", str(root)]) == 1
    assert "NOTES.md" in capsys.readouterr().err


@pytest.mark.parametrize(
    "name",
    ["readme.md", "README.MD", "CHANGES.markdown", "GUIDE.mdx", "HINTS.Md", "README.md.bak.md"],
)
def test_other_spellings_and_extensions_fail(tmp_path: Path, name: str) -> None:
    root = _git_repo(tmp_path, name)
    assert crm.scan(root) == [name]


def test_ignored_files_are_out_of_scope(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, "LOCAL.md")
    (root / ".gitignore").write_text("/LOCAL.md\n", encoding="utf-8")
    assert crm.scan(root) == []


def test_tracked_root_markdown_is_found(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, "README.md", "EXTRA.md")
    subprocess.run(["git", "-C", str(root), "add", "README.md", "EXTRA.md"], check=True)
    assert crm.scan(root) == ["EXTRA.md"]


def test_non_markdown_root_files_pass(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, "Makefile", "LICENSE", "notes.txt", "md")
    assert crm.scan(root) == []


def test_root_outside_a_repository_is_an_error(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    assert crm.main(["--root", str(missing)]) == 2


def _index_entry(root: Path, raw_name: bytes) -> None:
    """Add an index entry whose name is not valid UTF-8 (no file on disk needed)."""
    blob = subprocess.run(
        ["git", "-C", str(root), "hash-object", "-w", "--stdin"],
        input=b"# x\n",
        check=True,
        capture_output=True,
    ).stdout.strip()
    subprocess.run(
        [
            b"git",
            b"-C",
            os.fsencode(root),
            b"update-index",
            b"--add",
            b"--cacheinfo",
            b"100644," + blob + b"," + raw_name,
        ],
        check=True,
    )


def test_non_utf8_root_markdown_name_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _git_repo(tmp_path, *_ALLOWED)
    _index_entry(root, b"NOTES\xff.md")
    assert crm.main(["--root", str(root)]) == 1
    assert "NOTES\\xff.md" in capsys.readouterr().err


def test_non_utf8_name_below_the_root_passes(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, *_ALLOWED)
    _index_entry(root, b"docs/notes\xff.md")
    assert crm.main(["--root", str(root)]) == 0
