"""Data reads a platform catalog that holds widgets (platform-services.v1 `widgets[]`).

The core renders widgets from 1.16 on, and modules declare them in their
entries. A reader that knows no `widgets` refuses the whole document, so Data
would lose every source, the frame's targets and Studio's handover with it.
"""

from __future__ import annotations

from pathlib import Path

from papaia_kit.catalog import ServicesReader
from source_double import entry, operation, write_catalog

from papaia_data.sources.catalog import SourceCatalog

ADDRESS = "http://archive-mcp:8000/mcp"
WIDGETS = [
    {
        "id": "inbox",
        "title": {"de": "Neu im Posteingang", "en": "New in the inbox"},
        "operation": "find",
        "input": {"query": "tag:inbox"},
        "content_type": "list",
        "refresh": 300,
        "visible_for_roles": ["archive-member"],
    }
]


def _write(tmp_path: Path) -> Path:
    path = tmp_path / "services.json"
    declared = entry("archive", "mcp-archive", ADDRESS, [operation("find")], widgets=WIDGETS)
    write_catalog(path, [declared])
    return path


def test_the_catalog_with_widgets_is_read_whole(tmp_path: Path) -> None:
    catalog = ServicesReader(_write(tmp_path)).get()
    assert catalog is not None
    (widget,) = catalog.entries["archive"].data["widgets"]
    assert (widget["id"], widget["content_type"]) == ("inbox", "list")


def test_the_sources_of_a_catalog_with_widgets_are_offered(tmp_path: Path) -> None:
    offered = SourceCatalog(_write(tmp_path)).sources()
    assert [source["id"] for source in offered] == ["archive"]
