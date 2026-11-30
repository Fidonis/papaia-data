"""The PDF of the proof report: written in memory, plain and deterministic (d&a 1.13)."""

from __future__ import annotations

import re

import pytest

from papaia_data.archive.pdf import MAX_LINES_PER_PAGE, WIDTH, render


def _shown(document: bytes) -> list[str]:
    shown = []
    for raw in re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", document, re.DOTALL):
        shown.append(re.sub(rb"\\(.)", rb"\1", raw).decode("cp1252"))
    return shown


def test_cross_reference_table_points_at_every_object() -> None:
    document = render("Bericht", [("Überschrift", "heading"), ("Zeile", "text")])
    start = int(re.search(rb"startxref\n(\d+)\n", document).group(1))  # type: ignore[union-attr]
    assert document[start:].startswith(b"xref\n")
    table = document[start:].split(b"\n")
    count = int(table[1].split()[1])
    offsets = [int(line.split()[0]) for line in table[3 : 2 + count]]
    for number, offset in enumerate(offsets, start=1):
        assert document[offset:].startswith(f"{number} 0 obj".encode())
    assert document.startswith(b"%PDF-1.4\n")
    assert document.endswith(b"%%EOF\n")


def test_text_is_escaped_and_encoded_for_the_standard_fonts() -> None:
    document = render("Titel (A)", [("Größe (in \\ Klammern) – ✓", "text")])
    shown = _shown(document)
    assert "Titel (A)" in shown
    # cp1252 holds umlauts and the dash; a sign outside it is replaced.
    assert "Größe (in \\ Klammern) – ?" in shown
    assert b"/WinAnsiEncoding" in document


def test_long_lines_wrap_and_long_reports_continue_on_new_pages() -> None:
    lines = [(f"Zeile {n:03d}", "mono") for n in range(MAX_LINES_PER_PAGE * 2)]
    lines.append(("wort " * 60, "text"))
    document = render("Lang", lines)
    assert len(re.findall(rb"/Type /Page\b", document)) == 3  # noqa: PLR2004
    shown = _shown(document)
    assert "Zeile 000" in shown
    assert f"Zeile {MAX_LINES_PER_PAGE * 2 - 1:03d}" in shown
    assert all(len(line) <= WIDTH for line in shown)
    assert sum(line.count("wort") for line in shown) == 60  # noqa: PLR2004


def test_same_input_gives_the_same_bytes() -> None:
    lines = [("a", "heading"), ("b", "text"), ("c", "mono")]
    assert render("T", lines) == render("T", lines)


def test_unknown_style_is_refused() -> None:
    with pytest.raises(ValueError, match="style"):
        render("T", [("a", "blink")])  # type: ignore[list-item]
