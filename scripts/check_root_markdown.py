"""Root-level Markdown allowlist (PLT-55, repository discipline before publication).

Only the documents a public repository is expected to carry may sit as Markdown
files in the repository root. Every other Markdown file belongs under ``docs/``
or does not belong in the repository at all, so a new root-level document has
to be added to the allowlist below in a reviewed change. ``AGENTS.md`` is allowed
as a short neutral guide that points to ``CONTRIBUTING.md``.

Scans every file git would version (tracked plus new, not ignored). The match
is case-sensitive for the allowed names and case-insensitive for the Markdown
extensions, so ``readme.md`` or ``NOTES.MD`` fail as well.

Usage: uv run python scripts/check_root_markdown.py [--root DIR]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent

ALLOWED = frozenset(
    {
        "AGENTS.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "README.md",
        "SECURITY.md",
        "THIRD_PARTY_LICENSES.md",
        "TRADEMARK.md",
    }
)
_MARKDOWN_SUFFIXES = frozenset({".md", ".markdown", ".mdx"})


def _root_files(root: Path) -> list[PurePosixPath]:
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout
    # File names are bytes; fsdecode keeps names that are not valid UTF-8
    # (surrogateescape) so they are checked instead of aborting the scan.
    paths = {PurePosixPath(os.fsdecode(p)) for p in out.split(b"\0") if p}
    return sorted(p for p in paths if len(p.parts) == 1)


def _printable(name: str) -> str:
    """Show bytes that are not valid UTF-8 as escapes, so reporting cannot fail."""
    return os.fsencode(name).decode("utf-8", "backslashreplace")


def scan(root: Path) -> list[str]:
    """Return the root-level Markdown files that are not on the allowlist."""
    return [
        p.name
        for p in _root_files(root)
        if p.suffix.lower() in _MARKDOWN_SUFFIXES and p.name not in ALLOWED
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PLT-55 root-level Markdown allowlist")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    try:
        offenders = scan(args.root)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"check-root-markdown: cannot list files under {args.root}: {exc}", file=sys.stderr)
        return 2
    if offenders:
        print("Root-level Markdown check failed (PLT-55):", file=sys.stderr)
        print(
            "\n".join(
                f"  {_printable(name)}: not allowed in the repository root" for name in offenders
            ),
            file=sys.stderr,
        )
        print(f"Allowed: {', '.join(sorted(ALLOWED))}", file=sys.stderr)
        return 1
    print("check-root-markdown: only allowed Markdown files in the repository root.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
