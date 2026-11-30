"""Structure rules of the accessibility baseline, checked in process (PLT-75-A1, A2, A4, A6).

The browser run of axe-core and the keyboard walk need the running service
and a browser; they are part of the kit's audit over the page list. What a
rendered document already decides is checked here on every page, in both
languages and both themes, without a browser:

- `lang` is the language of the person; the title is "<page> – Data – <installation>";
- the first focusable element is the skip link to `#pk-main`;
- exactly one `main`, every `nav` has a name, exactly one `h1`, no heading
  level is skipped;
- ids are unique, every id reference (`aria-labelledby`, `aria-describedby`,
  `aria-controls`, `for`, in-page links) points at an element of the page;
- every link, button, summary and field has an accessible name, every image
  an `alt`, every symbol is hidden from assistive technology;
- no positive `tabindex` (focus order follows reading order), no inline
  script or style (`outline: none` cannot come from the module);
- the viewport allows zoom (`user-scalable=no` and `maximum-scale` are refused).

`problems(document, lang=..., title=...)` returns the findings; an empty list
passes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_FOCUSABLE_INPUTS = frozenset({"button", "select", "textarea", "summary"})
_NAMED = frozenset({"a", "button", "summary"})
_FIELDS = frozenset({"input", "select", "textarea"})
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                   "source", "track", "wbr"})  # fmt: skip
_ID_REFS = ("aria-labelledby", "aria-describedby", "aria-controls")
_HEADING = re.compile(r"^h([1-6])$")


@dataclass
class _Open:
    tag: str
    attrs: dict[str, str | None]
    text: str = ""
    hidden: bool = False


@dataclass
class _Document:
    lang: str | None = None
    title: str = ""
    viewport: str | None = None
    first_focusable: tuple[str, dict[str, str | None]] | None = None
    mains: int = 0
    headings: list[int] = field(default_factory=list)
    ids: list[str] = field(default_factory=list)
    refs: list[tuple[str, str]] = field(default_factory=list)
    labels_for: set[str] = field(default_factory=set)
    problems: list[str] = field(default_factory=list)


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.doc = _Document()
        self.stack: list[_Open] = []
        self.in_title = False
        self.label_depth = 0

    # -- helpers -------------------------------------------------------------------

    def _hidden(self) -> bool:
        return any(item.hidden for item in self.stack)

    def _focusable(self, tag: str, attrs: dict[str, str | None]) -> bool:
        if tag == "a":
            return attrs.get("href") is not None
        if tag == "input":
            return attrs.get("type") != "hidden"
        return tag in _FOCUSABLE_INPUTS or attrs.get("tabindex") not in (None, "-1")

    # -- parser hooks --------------------------------------------------------------

    def handle_starttag(self, tag: str, raw: list[tuple[str, str | None]]) -> None:  # noqa: C901, PLR0912 - one rule per branch
        attrs = dict(raw)
        doc = self.doc
        if tag == "html":
            doc.lang = attrs.get("lang")
        elif tag == "title":
            self.in_title = True
        elif tag == "meta" and attrs.get("name") == "viewport":
            doc.viewport = attrs.get("content") or ""
        elif tag == "main":
            doc.mains += 1
        elif tag == "nav" and not (attrs.get("aria-label") or attrs.get("aria-labelledby")):
            doc.problems.append("nav without a name")
        elif tag == "img" and attrs.get("alt") is None:
            doc.problems.append("img without alt")
        elif tag == "svg" and attrs.get("aria-hidden") != "true":
            doc.problems.append("symbol not hidden from assistive technology")
        elif tag == "style":
            doc.problems.append("inline style element")
        elif tag == "script" and not attrs.get("src"):
            doc.problems.append("inline script")
        elif tag == "label":
            self.label_depth += 1
            if attrs.get("for"):
                doc.labels_for.add(attrs["for"] or "")
        if heading := _HEADING.match(tag):
            doc.headings.append(int(heading.group(1)))
        if "style" in attrs:
            doc.problems.append(f"style attribute on {tag}")
        if any(name.startswith("on") for name in attrs):
            doc.problems.append(f"event handler attribute on {tag}")
        tabindex = attrs.get("tabindex")
        if tabindex is not None and tabindex.lstrip("-").isdigit() and int(tabindex) > 0:
            doc.problems.append(f"positive tabindex on {tag}")
        if element_id := attrs.get("id"):
            doc.ids.append(element_id)
        for name in _ID_REFS:
            for target in (attrs.get(name) or "").split():
                doc.refs.append((name, target))
        href = attrs.get("href") or ""
        if tag == "a" and href.startswith("#") and len(href) > 1:
            doc.refs.append(("href", href[1:]))
        if tag in _FIELDS and attrs.get("type") != "hidden":
            named = attrs.get("aria-label") or attrs.get("aria-labelledby")
            if not named and attrs.get("id") is None and self.label_depth == 0:
                doc.problems.append(f"{tag} without a label")
            elif not named and self.label_depth == 0:
                doc.refs.append(("label", attrs.get("id") or ""))
        if doc.first_focusable is None and self._focusable(tag, attrs) and not self._hidden():
            doc.first_focusable = (tag, attrs)
        if tag not in _VOID:
            self.stack.append(_Open(tag, attrs, hidden=attrs.get("aria-hidden") == "true"))

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag == "label":
            self.label_depth = max(0, self.label_depth - 1)
        if tag in _VOID:
            return
        while self.stack:
            item = self.stack.pop()
            if item.tag in _NAMED and not (
                item.text.strip()
                or item.attrs.get("aria-label")
                or item.attrs.get("aria-labelledby")
            ):
                self.doc.problems.append(f"{item.tag} without an accessible name")
            if self.stack and not item.hidden:
                self.stack[-1].text += " " + item.text
            if item.tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.doc.title += data
        if self.stack and not self._hidden():
            self.stack[-1].text += data


def _head(doc: _Document, lang: str, title: str) -> list[str]:
    found = []
    if doc.lang != lang:
        found.append(f"lang is {doc.lang!r}, expected {lang!r}")
    if doc.title.strip() != title:
        found.append(f"title is {doc.title.strip()!r}, expected {title!r}")
    viewport = (doc.viewport or "").replace(" ", "")
    if "width=device-width" not in viewport:
        found.append("viewport without width=device-width")
    if "user-scalable=no" in viewport or "maximum-scale" in viewport:
        found.append("viewport blocks zoom")
    return found


def _structure(doc: _Document) -> list[str]:
    found = []
    first = doc.first_focusable
    if first is None or first[0] != "a" or first[1].get("href") != "#pk-main":
        found.append(f"first focusable element is not the skip link: {first}")
    if doc.mains != 1:
        found.append(f"{doc.mains} main elements")
    if doc.headings.count(1) != 1:
        found.append(f"{doc.headings.count(1)} h1 elements")
    previous = 1
    for level in doc.headings:
        if level > previous + 1:
            found.append(f"heading level skipped: h{previous} to h{level}")
        previous = level
    return found


def _references(doc: _Document) -> list[str]:
    found = []
    seen: set[str] = set()
    for element_id in doc.ids:
        if element_id in seen:
            found.append(f"duplicate id {element_id!r}")
        seen.add(element_id)
    for name, target in doc.refs:
        if name == "label":
            if target not in doc.labels_for:
                found.append(f"field {target!r} without a label")
        elif target not in seen:
            found.append(f"{name} points at missing id {target!r}")
    return found


def problems(document: str, *, lang: str, title: str) -> list[str]:
    """Findings of the baseline in one rendered page; empty when it passes."""
    parser = _Parser()
    parser.feed(document)
    parser.close()
    doc = parser.doc
    return [*doc.problems, *_head(doc, lang, title), *_structure(doc), *_references(doc)]
