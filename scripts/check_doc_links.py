"""Relative links in Markdown files resolve to versioned files (DAT-34, F-D19).

Scans every Markdown file git would version (tracked plus new, not ignored)
and checks each relative link target, from inline links, images and reference
definitions:

* the target must stay inside the repository;
* the target must be a versioned file, or a directory that holds one. A file
  that exists only locally (ignored or excluded, such as the unversioned
  working specification) is missing in every clone and fails as well.

Links with a scheme (``https:``, ``mailto:``), protocol-relative links and
pure anchors are skipped; anchors inside a file are not checked. Fenced code
blocks and inline code spans are not scanned.

Usage: uv run python scripts/check_doc_links.py [--root DIR]
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parent.parent

_MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")
_INLINE = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
_REFERENCE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    target: str
    reason: str


def _versioned(root: Path) -> set[PurePosixPath]:
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout
    return {PurePosixPath(os.fsdecode(p)) for p in out.split(b"\0") if p}


def _links(text: str) -> list[tuple[int, str]]:
    """Return (line number, raw target) of every link outside code."""
    found: list[tuple[int, str]] = []
    fence: str | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        marker = _FENCE.match(line)
        if fence is not None:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
                fence = None
            continue
        if marker:
            fence = marker.group(1)
            continue
        plain = _CODE_SPAN.sub("", line)
        targets = [m.group(1) for m in _INLINE.finditer(plain)]
        reference = _REFERENCE.match(plain)
        if reference:
            targets.append(reference.group(1))
        found.extend((number, t[1:-1] if t.startswith("<") else t) for t in targets)
    return found


def _check(
    root: Path, source: PurePosixPath, target: str, versioned: set[PurePosixPath]
) -> str | None:
    """Return the reason a target fails, or None when it resolves."""
    path_part = unquote(target.split("#", 1)[0].split("?", 1)[0])
    if not path_part:
        return None
    base = root if path_part.startswith("/") else root / source.parent
    resolved = Path(os.path.normpath(base / path_part.lstrip("/")))
    try:
        rel = PurePosixPath(resolved.relative_to(root).as_posix())
    except ValueError:
        return "leaves the repository"
    if not resolved.exists():
        return "missing"
    if rel in versioned:
        return None
    holds_versioned = rel == PurePosixPath(".") or any(rel in p.parents for p in versioned)
    if resolved.is_dir() and holds_versioned:
        return None
    return "not versioned"


def scan(root: Path) -> list[Finding]:
    """Return every relative link that does not resolve to a versioned file."""
    root = root.resolve()
    versioned = _versioned(root)
    findings: list[Finding] = []
    for source in sorted(versioned):
        if source.suffix.lower() not in _MARKDOWN_SUFFIXES:
            continue
        file = root / source
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="replace")
        for line, target in _links(text):
            if target.startswith(("#", "//")) or _SCHEME.match(target):
                continue
            reason = _check(root, source, target, versioned)
            if reason:
                findings.append(Finding(source.as_posix(), line, target, reason))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Relative links in Markdown files")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        findings = scan(args.root)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"check-doc-links: cannot list files under {args.root}: {exc}", file=sys.stderr)
        return 2
    if findings:
        print("Documentation link check failed:", file=sys.stderr)
        for f in findings:
            print(f"  {f.path}:{f.line}: {f.target}: {f.reason}", file=sys.stderr)
        return 1
    print("check-doc-links: every relative link resolves to a versioned file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
