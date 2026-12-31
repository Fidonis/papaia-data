#!/usr/bin/env python3
"""Gate over the report of the kit's design check (`pk-conform --design`, PLT-83).

`pk-conform --design` of the vendored kit checks the pages of ui/pages.yaml on a
running console against the kit's design rules (contract/design-review.md:
font, spacing scale, target gap, primary action, narrow text, outline,
reflow, appearance label) and axe, in both themes; it accepts known axe findings below
"serious" through `--known ui/a11y-known.yaml` but no known design findings.
This gate reads its report (`papaia.pk-design/1`) and `ui/design-known.yaml`,
which lists the design findings that only the page rebuild removes, each with
its ticket:

- a design finding passes only when an entry names its check and page;
- an entry that matches no finding is stale and fails, so the list shrinks
  with every rebuilt page;
- a failed accessibility part of the report fails.

The list has the form of ui/a11y-known.yaml: a YAML list of flat mappings with
exactly the fields check (a check of the installed kit), page (a path of
ui/pages.yaml), ticket (a ticket `DATA-<nnn>` or an issue
`Fidonis/papaia-data#<n>` of this repository) and reason; plain or
double-quoted values without escapes, comments on own lines. Messages name
checks, pages, themes, widths and line numbers only, never other values.

A row of the page list with placeholders (`/projects/{project_id}/steps/{step}`)
is checked at sample paths: `--samples FILE` names one path per line, each of
which must stand for such a row (every placeholder one segment of letters,
digits, `-` or `_`).

Usage: scripts/check_design.py --report FILE [--known FILE] [--page-list FILE]
       scripts/check_design.py --pages [FILE] [--samples FILE]   (the paths of the run)
Exit codes: 0 pass, 1 finding not listed, stale entry or accessibility failure,
2 a file is missing, unreadable, too large or malformed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

MAX_FILE = 256 * 1024
MAX_REPORT = 16 * 1024 * 1024

# The page list of the console and the known design findings.
PAGE_LIST = Path("ui/pages.yaml")
KNOWN = Path("ui/design-known.yaml")
_CHECK_ROW = re.compile(r"^\| `([a-z0-9]+(?:-[a-z0-9]+)*)` \|", re.MULTILINE)


def kit_checks() -> frozenset[str]:
    """The design checks of the installed kit: the rows of contract/design-review.md."""
    review = files("papaia_kit") / "_data" / "contract" / "design-review.md"
    checks = frozenset(_CHECK_ROW.findall(review.read_text(encoding="utf-8")))
    if not checks:
        raise RuntimeError("the installed kit names no design check")
    return checks


CHECKS = kit_checks()


_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
_SEGMENT = "[A-Za-z0-9_-]{1,64}"
MAX_SAMPLES = 64


def _template(path: str) -> re.Pattern[str]:
    """The paths a row with placeholders stands for: each placeholder one plain segment."""
    parts = _PLACEHOLDER.split(path)
    return re.compile(_SEGMENT.join(re.escape(part) for part in parts))


def design_pages(page_list: Path = PAGE_LIST, samples: Path | None = None) -> list[str]:
    """The paths of the design run: rows without placeholder, and the samples of the others.

    Without samples, rows with placeholders are left out; state rows never have a path.
    """
    doc = yaml.safe_load(_read(page_list, MAX_FILE))
    if not isinstance(doc, dict) or not isinstance(doc.get("pages"), list):
        raise KnownListError(f"{page_list.name}: a page list with pages expected")
    rows = [
        row["path"]
        for row in doc["pages"]
        if isinstance(row, dict) and isinstance(row.get("path"), str)
    ]
    paths = {row for row in rows if "{" not in row}
    if samples is not None:
        templates = [_template(row) for row in rows if "{" in row]
        lines = _read(samples, MAX_FILE).splitlines()
        if len(lines) > MAX_SAMPLES:
            raise KnownListError(f"{samples.name}: more than {MAX_SAMPLES} sample paths")
        for number, line in enumerate(lines, start=1):
            if not any(t.fullmatch(line) for t in templates):
                raise KnownListError(
                    f"{samples.name} line {number}: sample stands for no row with placeholders"
                )
            paths.add(line)
    return sorted(paths)


_FIELDS: dict[str, re.Pattern[str]] = {
    "check": re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*"),
    "page": re.compile(r"/[A-Za-z0-9._~/{}-]{0,200}"),
    # An issue (`<repo>#<number>`) or, until the issue exists, the plan's ticket id.
    # A ticket of this module or, once it exists, an issue of this repository.
    "ticket": re.compile(r"DATA-[0-9]{3}[a-z]?|Fidonis/papaia-data#[0-9]{1,7}"),
    "reason": re.compile(r".{10,500}"),
}
_LINE = re.compile(r"(- |  )([a-z_]+):(?: (.*))?")


class KnownListError(ValueError):
    """design-known.yaml is malformed."""


class ReportError(ValueError):
    """The report is not a papaia.pk-design/1 document."""


@dataclass(frozen=True)
class KnownEntry:
    check: str
    page: str
    ticket: str
    reason: str

    def matches(self, check: str, page: str) -> bool:
        return check == self.check and page == self.page


@dataclass(frozen=True)
class Finding:
    page: str
    theme: str
    viewport: str
    check: str


@dataclass
class Result:
    listed: list[Finding] = field(default_factory=list)
    unlisted: list[Finding] = field(default_factory=list)
    stale: list[KnownEntry] = field(default_factory=list)
    a11y_failed: bool = False

    @property
    def ok(self) -> bool:
        return not (self.unlisted or self.stale or self.a11y_failed)


def _scalar(raw: str, where: str) -> str:
    text = raw.strip()
    if text.startswith('"'):
        if not re.fullmatch(r'"[^"\\]*"', text):
            raise KnownListError(f"{where}: quoted value without escapes expected")
        return text[1:-1]
    if re.match(r"[\[{&*!|>'%@`]", text) or " #" in text:
        raise KnownListError(f'{where}: plain value or "quoted" value expected')
    return text


def _check_entry(index: int, values: dict[str, str]) -> None:
    for name, pattern in _FIELDS.items():
        if name not in values:
            raise KnownListError(f"design-known.yaml entry {index}: missing {name}")
        if not pattern.fullmatch(values[name]):
            raise KnownListError(f"design-known.yaml entry {index}: {name} has the wrong form")
    if values["check"] not in CHECKS:
        raise KnownListError(f"design-known.yaml entry {index}: not a design check of the kit")


def parse_known(text: str) -> list[KnownEntry]:
    """Read design-known.yaml strictly; raise KnownListError on any other form."""
    if len(text.encode("utf-8")) > MAX_FILE:
        raise KnownListError("design-known.yaml: larger than 256 KiB")
    raw: list[dict[str, str]] = []
    for number, line in enumerate(text.split("\n"), start=1):
        where = f"design-known.yaml line {number}"
        if re.fullmatch(r"\s*(#.*)?", line):
            continue
        match = _LINE.fullmatch(line)
        if match is None:
            raise KnownListError(f'{where}: expected "- key: value" or "  key: value"')
        lead, key, value = match.group(1), match.group(2), match.group(3) or ""
        if lead == "- ":
            raw.append({})
        if not raw:
            raise KnownListError(f'{where}: entry must start with "- "')
        if key not in _FIELDS:
            raise KnownListError(f"{where}: unknown field {key}")
        if key in raw[-1]:
            raise KnownListError(f"{where}: field {key} given twice")
        raw[-1][key] = _scalar(value, where)
    entries: list[KnownEntry] = []
    seen: set[tuple[str, str]] = set()
    for index, values in enumerate(raw, start=1):
        _check_entry(index, values)
        key = (values["check"], values["page"])
        if key in seen:
            raise KnownListError(f"design-known.yaml entry {index}: duplicate check and page")
        seen.add(key)
        entries.append(KnownEntry(**values))
    return entries


def check_pages(entries: Sequence[KnownEntry], pages: Iterable[str]) -> None:
    """Raise KnownListError for an entry whose page is not a path of the page list."""
    listed = set(pages)
    for index, entry in enumerate(entries, start=1):
        if entry.page not in listed:
            raise KnownListError(f"design-known.yaml entry {index}: page is not in ui/pages.yaml")


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 500:  # noqa: PLR2004
        raise ReportError(f"report: {what} must be a non-empty string")
    return value


def _findings(doc: object) -> list[Finding]:
    if not isinstance(doc, dict) or doc.get("format") != "papaia.pk-design/1":
        raise ReportError("report: format papaia.pk-design/1 expected")
    if doc.get("status") not in ("pass", "fail"):
        raise ReportError("report: status must be pass or fail")
    pages = doc.get("pages")
    if not isinstance(pages, list):
        raise ReportError("report: pages must be a list")
    found: list[Finding] = []
    for index, page in enumerate(pages, start=1):
        if not isinstance(page, dict) or not isinstance(page.get("findings"), list):
            raise ReportError(f"report: page {index} malformed")
        path = _text(page.get("page"), f"page {index} path")
        theme = _text(page.get("theme"), f"page {index} theme")
        viewport = _text(page.get("viewport"), f"page {index} viewport")
        for item in page["findings"]:
            if not isinstance(item, dict):
                raise ReportError(f"report: finding of page {index} malformed")
            check = _text(item.get("check"), f"finding of page {index} check")
            found.append(Finding(path, theme, viewport, check))
    return found


def _a11y_failed(doc: dict[str, Any]) -> bool:
    a11y = doc.get("a11y")
    if not isinstance(a11y, dict) or not isinstance(a11y.get("ok"), bool):
        raise ReportError("report: a11y.ok must be true or false")
    return not a11y["ok"]


def evaluate(doc: Any, known: Sequence[KnownEntry]) -> Result:
    """Sort the findings of a pk-design report into listed and unlisted ones."""
    findings = _findings(doc)
    result = Result(a11y_failed=_a11y_failed(doc))
    used: set[KnownEntry] = set()
    for finding in findings:
        entry = next((k for k in known if k.matches(finding.check, finding.page)), None)
        if entry is None:
            result.unlisted.append(finding)
        else:
            used.add(entry)
            result.listed.append(finding)
    result.stale = [k for k in known if k not in used]
    return result


def _read(path: Path, limit: int) -> str:
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name}: too large")
    return data.decode("utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--report", type=Path, help="report of pk-conform --design")
    action.add_argument(
        "--pages", type=Path, nargs="?", const=PAGE_LIST, help="print the paths of the design run"
    )
    parser.add_argument("--samples", type=Path, help="sample paths of rows with placeholders")
    parser.add_argument("--known", type=Path, default=KNOWN)
    parser.add_argument("--page-list", type=Path, default=PAGE_LIST)
    args = parser.parse_args(argv)
    try:
        if args.pages is not None:
            print("\n".join(design_pages(args.pages, args.samples)))
            return 0
        known = parse_known(_read(args.known, MAX_FILE))
        check_pages(known, design_pages(args.page_list))
        result = evaluate(json.loads(_read(args.report, MAX_REPORT)), known)
    except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as exc:
        # ValueError covers JSON errors, KnownListError and ReportError; a decoding
        # error would quote bytes of the file, so only its kind is named.
        message = "not UTF-8" if isinstance(exc, UnicodeDecodeError) else str(exc)
        if isinstance(exc, yaml.YAMLError):
            message = "page list is not YAML"
        print(f"check-design: cannot read the input: {message}", file=sys.stderr)
        return 2
    for f in result.unlisted:
        print(f"{f.page} ({f.theme}, {f.viewport}) {f.check}: not listed", file=sys.stderr)
    for k in result.stale:
        print(f"{k.page} {k.check}: stale entry ({k.ticket}), remove it", file=sys.stderr)
    if result.a11y_failed:
        print("accessibility: the report has blocking or unlisted findings", file=sys.stderr)
    if result.ok:
        print(f"check-design: pass ({len(result.listed)} listed finding(s) wait for their ticket)")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
