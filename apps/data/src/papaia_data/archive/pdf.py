"""A plain PDF written in memory, for the proof report (d&a 1.13).

The report is text only: a title, headings, sentences and table rows in a
fixed-width font. That needs the standard fonts of every PDF reader and no
library: the document is assembled here, byte by byte, never on disk.
Text is encoded as WinAnsi (cp1252, German umlauts included); a sign outside
it becomes "?". Content streams stay uncompressed and the document carries no
time or random id of its own, so the same input gives the same bytes.
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Sequence
from typing import Final, Literal

type Style = Literal["title", "heading", "text", "mono"]
type Line = tuple[str, Style]

# A4 portrait in points, margins of 2 cm.
PAGE_WIDTH: Final = 595
PAGE_HEIGHT: Final = 842
MARGIN: Final = 56
LEADING: Final = 14
MAX_LINES_PER_PAGE: Final = (PAGE_HEIGHT - 2 * MARGIN) // LEADING
# Characters per line: fits the text width in either font at its size.
WIDTH: Final = 88
# Font resource and size per style.
_FONTS: Final[dict[str, tuple[str, int]]] = {
    "title": ("F2", 14),
    "heading": ("F2", 11),
    "text": ("F1", 10),
    "mono": ("F3", 9),
}
_BASE_FONTS: Final = (("F1", "Helvetica"), ("F2", "Helvetica-Bold"), ("F3", "Courier"))
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _literal(text: str) -> bytes:
    """`text` as a PDF string literal: WinAnsi, with `\\`, `(` and `)` escaped."""
    raw = _CONTROL.sub(" ", text).encode("cp1252", errors="replace")
    escaped = raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
    return b"(" + escaped + b")"


def _wrapped(lines: Sequence[Line]) -> list[Line]:
    out: list[Line] = []
    for text, style in lines:
        if style not in _FONTS:
            raise ValueError(f"unknown style {style!r}")
        if len(text) <= WIDTH:
            out.append((text, style))
            continue
        pieces = textwrap.wrap(text, WIDTH, break_long_words=True, break_on_hyphens=False)
        out.extend((piece, style) for piece in pieces or [""])
    return out


def _page_stream(lines: Sequence[Line]) -> bytes:
    parts: list[bytes] = []
    y = PAGE_HEIGHT - MARGIN
    for text, style in lines:
        y -= LEADING
        if text:
            font, size = _FONTS[style]
            parts.append(
                b"BT /%s %d Tf %d %d Td %s Tj ET" % (font.encode(), size, MARGIN, y, _literal(text))
            )
    return b"\n".join(parts) + b"\n"


def render(title: str, lines: Sequence[Line]) -> bytes:
    """The document: `title` on top of the first page, then `lines`, page after page."""
    body = _wrapped([(title, "title"), ("", "text"), *lines])
    pages = [
        body[start : start + MAX_LINES_PER_PAGE]
        for start in range(0, len(body), MAX_LINES_PER_PAGE)
    ]
    # Objects: 1 catalog, 2 page tree, 3-5 fonts, 6 information, then page and
    # content of each page.
    first_page = 7
    kids = b" ".join(b"%d 0 R" % (first_page + 2 * n) for n in range(len(pages)))
    fonts = b" ".join(
        b"/%s %d 0 R" % (name.encode(), 3 + n) for n, (name, _) in enumerate(_BASE_FONTS)
    )
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages)),
        *(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
            % base.encode()
            for _, base in _BASE_FONTS
        ),
        b"<< /Title %s /Producer (papaia Data) >>" % _literal(title),
    ]
    for number, page in enumerate(pages):
        content = first_page + 2 * number + 1
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
            b"/Resources << /Font << %s >> >> /Contents %d 0 R >>"
            % (PAGE_WIDTH, PAGE_HEIGHT, fonts, content)
        )
        stream = _page_stream(page)
        objects.append(b"<< /Length %d >>\nstream\n%sendstream" % (len(stream), stream))
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, obj)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % start
    return bytes(out)
