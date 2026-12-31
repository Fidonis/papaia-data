"""Gate over the kit's design check and the list of known design findings (PLT-83, F-D16).

`pk-conform --design` of the vendored kit writes a `papaia.pk-design/1` report
for the pages of ui/pages.yaml; scripts/check_design.py decides on it with
ui/design-known.yaml. These tests need no browser.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import check_design
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PAGES_FILE = ROOT / "ui" / "pages.yaml"
KNOWN_FILE = ROOT / "ui" / "design-known.yaml"

GOOD = """\
# comment
- check: narrow-text
  page: /help
  ticket: DATA-034
  reason: the help text wraps into a narrow column until the rebuild
"""


def _page_paths() -> set[str]:
    doc = yaml.safe_load(PAGES_FILE.read_text(encoding="utf-8"))
    return {row["path"] for row in doc["pages"] if "path" in row}


# -- the checks of the kit ----------------------------------------------------------------


def test_checks_are_read_from_the_installed_kit() -> None:
    expected = {
        "font",
        "spacing-scale",
        "target-gap",
        "primary-action",
        "narrow-text",
        "outline",
        "reflow",
        # A switch must name the appearance it turns on.
        "appearance-label",
    }
    assert expected == check_design.CHECKS


# -- the pages of the design run ----------------------------------------------------------


FIXED_PAGES = ["/", "/_kit/specimen", "/ask", "/catalog", "/help", "/projects"]
STEP = "/projects/p-0123456789abcdef/steps/{}"


def test_design_pages_are_the_paths_of_the_page_list() -> None:
    pages = check_design.design_pages(PAGES_FILE)
    assert pages == FIXED_PAGES
    assert set(pages) <= _page_paths()


def test_samples_stand_for_the_rows_with_placeholders(tmp_path: Path) -> None:
    samples = tmp_path / "samples.txt"
    steps = [
        STEP.format(s) for s in ("question", "dataset", "metric", "preview", "confirm", "handover")
    ]
    samples.write_text("\n".join(steps) + "\n", encoding="utf-8")
    pages = check_design.design_pages(PAGES_FILE, samples)
    assert pages == sorted([*FIXED_PAGES, *steps])


@pytest.mark.parametrize(
    "sample",
    [
        "/projects/p-0123456789abcdef/steps",  # matches no row
        "/projects/../steps/metric",  # a segment outside the placeholder form
        "/help",  # a fixed page is no sample
        "/projects/p-1/steps/metric?x=1",
        "",
    ],
)
def test_a_sample_must_stand_for_a_row_with_placeholders(tmp_path: Path, sample: str) -> None:
    samples = tmp_path / "samples.txt"
    samples.write_text(sample + "\n", encoding="utf-8")
    with pytest.raises(check_design.KnownListError, match="sample"):
        check_design.design_pages(PAGES_FILE, samples)


def test_pages_option_takes_the_samples(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    samples = tmp_path / "samples.txt"
    samples.write_text(STEP.format("metric") + "\n", encoding="utf-8")
    assert check_design.main(["--pages", str(PAGES_FILE), "--samples", str(samples)]) == 0
    assert STEP.format("metric") in capsys.readouterr().out.split()


def test_design_pages_skip_rows_with_placeholders_and_state_rows(tmp_path: Path) -> None:
    doc = yaml.safe_load(PAGES_FILE.read_text(encoding="utf-8"))
    doc["pages"].append({**doc["pages"][0], "path": "/projects/{project}"})
    path = tmp_path / "pages.yaml"
    path.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    assert "/projects/{project}" not in check_design.design_pages(path)


def test_pages_option_prints_one_path_per_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert check_design.main(["--pages", str(PAGES_FILE)]) == 0
    assert capsys.readouterr().out.split() == FIXED_PAGES


# -- the list of known design findings ----------------------------------------------------


def test_design_known_list_is_well_formed() -> None:
    entries = check_design.parse_known(KNOWN_FILE.read_text(encoding="utf-8"))
    check_design.check_pages(entries, _page_paths())
    for entry in entries:
        assert entry.page in _page_paths(), entry.page
        assert entry.check in check_design.CHECKS, entry.check
        # Only the page rebuild of this module removes a listed finding.
        assert entry.ticket == "DATA-034", entry.ticket


def test_known_list_has_the_form_of_the_a11y_list() -> None:
    a11y = (ROOT / "ui" / "a11y-known.yaml").read_text(encoding="utf-8")
    known = KNOWN_FILE.read_text(encoding="utf-8")
    for text in (a11y, known):
        assert text.startswith("# Known ")
    assert "ticket" in known and "reason" in known


def test_parse_known_reads_the_form() -> None:
    (entry,) = check_design.parse_known(GOOD)
    assert entry == check_design.KnownEntry(
        check="narrow-text",
        page="/help",
        ticket="DATA-034",
        reason="the help text wraps into a narrow column until the rebuild",
    )
    assert check_design.parse_known("# nothing\n") == []


def test_parse_known_accepts_issues_of_this_repository() -> None:
    (entry,) = check_design.parse_known(GOOD.replace("DATA-034", "Fidonis/papaia-data#41"))
    assert entry.ticket == "Fidonis/papaia-data#41"


@pytest.mark.parametrize(
    "text",
    [
        GOOD.replace("check: narrow-text", "rule: narrow-text"),  # unknown field
        GOOD.replace("  ticket: DATA-034\n", ""),  # missing field
        GOOD + "  ticket: DATA-034\n",  # field twice
        GOOD.replace("page: /help", "page: help"),  # page form
        GOOD.replace("ticket: DATA-034", "ticket: soon"),  # ticket form
        GOOD.replace("ticket: DATA-034", "ticket: MEB-028"),  # ticket of another module
        GOOD.replace("ticket: DATA-034", "ticket: Fidonis/papaia-me#3"),  # other repo
        GOOD.replace("check: narrow-text", "check: colour"),  # not a check of the kit
        GOOD.replace("check: narrow-text", "check: Narrow!"),  # check form
        GOOD.replace("the help text wraps into a narrow column until the rebuild", "short"),
        GOOD + GOOD.replace("# comment\n", ""),  # duplicate check and page
        "  check: narrow-text\n",  # no leading entry
        GOOD.replace("check: narrow-text", "check: [narrow-text]"),  # flow value
        GOOD.replace("page: /help", 'page: "/\\x"'),  # escape in quotes
        "x" * (check_design.MAX_FILE + 1),  # too large
    ],
)
def test_parse_known_rejects_malformed_lists(text: str) -> None:
    with pytest.raises(check_design.KnownListError):
        check_design.parse_known(text)


def test_check_pages_rejects_a_page_outside_the_page_list() -> None:
    entries = check_design.parse_known(GOOD.replace("page: /help", "page: /elsewhere"))
    with pytest.raises(check_design.KnownListError, match="ui/pages.yaml"):
        check_design.check_pages(entries, _page_paths())


# -- the gate over the report -------------------------------------------------------------


def report(
    findings: dict[tuple[str, str, str], list[str]] | None = None, *, a11y_ok: bool = True
) -> dict[str, Any]:
    pages = []
    for page in ("/", "/help"):
        for theme in ("light", "dark"):
            for viewport in ("desktop", "mobile"):
                checks = (findings or {}).get((page, theme, viewport), [])
                pages.append(
                    {
                        "page": page,
                        "theme": theme,
                        "viewport": viewport,
                        "findings": [{"check": c, "message": f"{c} off"} for c in checks],
                    }
                )
    failed = any((findings or {}).values()) or not a11y_ok
    return {
        "format": "papaia.pk-design/1",
        "status": "fail" if failed else "pass",
        "pages": pages,
        "a11y": {"ok": a11y_ok, "blocking": [], "unlisted": [], "listed": [], "stale": []},
    }


KNOWN = check_design.parse_known(GOOD)


def test_gate_passes_a_clean_report() -> None:
    result = check_design.evaluate(report(), [])
    assert result.ok
    assert result.unlisted == [] and result.stale == [] and result.listed == []


def test_gate_accepts_listed_findings_in_any_theme_and_width() -> None:
    finding = ["narrow-text"]
    found = {("/help", "light", "desktop"): finding, ("/help", "dark", "mobile"): finding}
    result = check_design.evaluate(report(found), KNOWN)
    assert result.ok
    assert len(result.listed) == 2


def test_gate_fails_unlisted_findings_and_stale_entries() -> None:
    result = check_design.evaluate(report({("/", "dark", "mobile"): ["font"]}), KNOWN)
    assert not result.ok
    assert [(f.page, f.theme, f.viewport, f.check) for f in result.unlisted] == [
        ("/", "dark", "mobile", "font")
    ]
    assert result.stale == KNOWN


def test_gate_fails_accessibility_findings() -> None:
    result = check_design.evaluate(report(a11y_ok=False), [])
    assert not result.ok
    assert result.a11y_failed


@pytest.mark.parametrize(
    "doc",
    [
        {},
        {"format": "papaia.pk-design/2", "status": "pass", "pages": [], "a11y": {"ok": True}},
        {"format": "papaia.pk-design/1", "status": "maybe", "pages": [], "a11y": {"ok": True}},
        {"format": "papaia.pk-design/1", "status": "pass", "pages": "x", "a11y": {"ok": True}},
        {"format": "papaia.pk-design/1", "status": "pass", "pages": [], "a11y": {}},
        {
            "format": "papaia.pk-design/1",
            "status": "pass",
            "pages": [{"page": "/", "theme": "light", "viewport": "desktop", "findings": [1]}],
            "a11y": {"ok": True},
        },
    ],
)
def test_gate_rejects_malformed_reports(doc: dict[str, Any]) -> None:
    with pytest.raises(check_design.ReportError):
        check_design.evaluate(doc, [])


def test_gate_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    known = tmp_path / "design-known.yaml"
    known.write_text(GOOD, encoding="utf-8")
    path = tmp_path / "report.json"
    args = ["--report", str(path), "--known", str(known), "--page-list", str(PAGES_FILE)]
    path.write_text(json.dumps(report({("/help", "light", "desktop"): ["narrow-text"]})), "utf-8")
    assert check_design.main(args) == 0
    path.write_text(json.dumps(report({("/", "light", "desktop"): ["font"]})), "utf-8")
    assert check_design.main(args) == 1
    err = capsys.readouterr().err
    assert "font" in err and "stale" in err
    path.write_text("{", encoding="utf-8")
    assert check_design.main(args) == 2
    known.write_text(GOOD.replace("page: /help", "page: /elsewhere"), encoding="utf-8")
    assert check_design.main(args) == 2
    assert check_design.main(["--report", str(tmp_path / "missing"), "--known", str(known)]) == 2
