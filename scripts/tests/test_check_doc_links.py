"""Relative links in versioned Markdown files resolve to versioned files (DAT-34, F-D19)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import check_doc_links as cdl

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name, content in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return tmp_path


def _targets(findings: list[cdl.Finding]) -> list[str]:
    return [f.target for f in findings]


def test_this_repository_passes() -> None:
    assert cdl.main(["--root", str(REPO_ROOT)]) == 0


def test_existing_relative_links_pass(tmp_path: Path) -> None:
    root = _git_repo(
        tmp_path,
        {
            "README.md": "See [docs](docs/a.md), [dir](docs/) and [top](/LICENSE).\n",
            "LICENSE": "MIT\n",
            "docs/a.md": 'Back to [readme](../README.md#layout) and [b](b%20c.md "title").\n',
            "docs/b c.md": "[ref]: ./a.md\n",
        },
    )
    assert cdl.scan(root) == []
    assert cdl.main(["--root", str(root)]) == 0


def test_missing_target_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _git_repo(tmp_path, {"docs/a.md": "intro\n\nSee [gone](missing.md).\n"})
    findings = cdl.scan(root)
    assert [(f.path, f.line, f.target, f.reason) for f in findings] == [
        ("docs/a.md", 3, "missing.md", "missing")
    ]
    assert cdl.main(["--root", str(root)]) == 1
    assert "docs/a.md:3: missing.md: missing" in capsys.readouterr().err


def test_reference_definition_is_checked(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {"a.md": "[x][1]\n\n[1]: <old/spec.md>\n"})
    assert _targets(cdl.scan(root)) == ["old/spec.md"]


def test_image_links_are_checked(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {"a.md": "![plot](img/plot.png)\n"})
    assert _targets(cdl.scan(root)) == ["img/plot.png"]


def test_link_to_an_ignored_file_fails(tmp_path: Path) -> None:
    """A local, unversioned file exists here but is missing in every clone."""
    root = _git_repo(
        tmp_path,
        {
            ".gitignore": "/docs/spec/local.md\n",
            "docs/spec/local.md": "# local\n",
            "docs/a.md": "[spec](spec/local.md)\n",
        },
    )
    findings = cdl.scan(root)
    assert [(f.target, f.reason) for f in findings] == [("spec/local.md", "not versioned")]


def test_link_to_a_directory_without_versioned_files_fails(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {".gitignore": "/out/\n", "out/x.txt": "x\n", "a.md": "[o](out/)\n"})
    (tmp_path / "empty").mkdir()
    (tmp_path / "b.md").write_text("[e](empty)\n", encoding="utf-8")
    assert sorted((f.target, f.reason) for f in cdl.scan(root)) == [
        ("empty", "not versioned"),
        ("out/", "not versioned"),
    ]


def test_link_leaving_the_repository_fails(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "sibling.md").write_text("# outside\n", encoding="utf-8")
    root = _git_repo(repo, {"docs/a.md": "[s](../../sibling.md)\n"})
    findings = cdl.scan(root)
    assert [(f.target, f.reason) for f in findings] == [
        ("../../sibling.md", "leaves the repository")
    ]


@pytest.mark.parametrize(
    "target",
    [
        "https://example.org/x.md",
        "http://example.org",
        "mailto:security@example.org",
        "#section",
        "//example.org/x",
    ],
)
def test_external_and_anchor_links_are_skipped(tmp_path: Path, target: str) -> None:
    root = _git_repo(tmp_path, {"a.md": f"[x]({target})\n"})
    assert cdl.scan(root) == []


def test_code_is_not_scanned(tmp_path: Path) -> None:
    text = (
        "Inline `[a](missing-inline.md)` stays code.\n"
        "```markdown\n[b](missing-fenced.md)\n```\n"
        "~~~\n[c](missing-tilde.md)\n~~~\n"
        "After the fence [d](missing-after.md).\n"
    )
    root = _git_repo(tmp_path, {"a.md": text})
    assert _targets(cdl.scan(root)) == ["missing-after.md"]


def test_table_cells_with_links_are_checked(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {"a.md": "| ADR | Link |\n|---|---|\n| 0001 | [x](adr/0001.md) |\n"})
    assert [(f.line, f.target) for f in cdl.scan(root)] == [(3, "adr/0001.md")]


def test_only_markdown_files_are_scanned(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {"notes.txt": "[x](missing.md)\n", "a.markdown": "[y](gone.md)\n"})
    assert _targets(cdl.scan(root)) == ["gone.md"]


def test_root_outside_a_repository_is_an_error(tmp_path: Path) -> None:
    assert cdl.main(["--root", str(tmp_path / "missing")]) == 2
