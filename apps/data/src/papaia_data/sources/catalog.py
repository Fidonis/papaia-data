"""Sources as the platform catalog offers them (d&a 1.5 no. 4, DAT-09, PLT-47).

Data knows sources only through `services.json`, read with the kit's reader:
an entry of kind `mcp` that admits persons and declares at least one reading
tool is a source. No file of Data lists sources, so a new catalog entry appears
without any change to Data, and Data never names the address of a source
outside the call itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from papaia_kit import data_classes
from papaia_kit.catalog import Entry, ServicesReader
from papaia_kit.errors import ErrorClass

from papaia_data.sources.errors import SourceError

# The catalog admits more than papaia.audit/1 records as `catalog_id` and
# `operation`; a call that cannot be recorded is neither offered nor made.
ENTRY_ID: Final = re.compile(r"(?=.{1,128}\Z)[a-z0-9][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)*")
TOOL: Final = re.compile(r"(?=.{1,64}\Z)[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")


@dataclass(frozen=True)
class Source:
    """One catalog entry Data can read from."""

    id: str
    audience: str
    address: str
    entry: Entry

    def operation(self, name: str) -> Mapping[str, Any] | None:
        """The declared tool `name`, or None when the entry does not (or no longer) declare it."""
        return next((op for op in _tools(self.entry) if op["name"] == name), None)


def _tools(entry: Entry) -> tuple[Mapping[str, Any], ...]:
    return tuple(
        op
        for op in entry.data.get("operations", ())
        if op["via"] == "tools" and TOOL.fullmatch(op["name"])
    )


def _is_source(entry: Entry) -> bool:
    return (
        entry.kind == "mcp"
        and "person" in entry.data["identity"]
        and ENTRY_ID.fullmatch(entry.id) is not None
    )


def _is_write(declared: Mapping[str, Any] | None) -> bool:
    """A declared tool that writes and is never repeated by the caller."""
    return (
        declared is not None
        and declared["effect"] == "write"
        and declared.get("retry") == "at_most_once"
    )


def _listed(entry: Entry) -> dict[str, Any] | None:
    reading = [op for op in _tools(entry) if op["effect"] == "read"]
    if not reading:
        return None
    listed: dict[str, Any] = {
        "id": entry.id,
        "provider": entry.provider,
        "version": entry.version,
        "title": dict(entry.data["title"]),
        "audience": entry.data["audience"],
        "operations": [
            {
                "name": op["name"],
                "version": op["version"],
                "title": dict(op["title"]),
                "data_class_max": op["data_class_max"],
            }
            for op in reading
        ],
    }
    if "description" in entry.data:
        listed["description"] = dict(entry.data["description"])
    return listed


class SourceCatalog:
    """The sources of the mounted catalog; a missing catalog offers none."""

    def __init__(self, path: Path) -> None:
        self._reader = ServicesReader(path)

    def refresh(self) -> None:
        """Look at the file now instead of within the reader's 30 s."""
        self._reader.refresh()

    def sources(self) -> list[dict[str, Any]]:
        """What `GET /api/v1/sources` shows: catalog ids, titles and reading tools."""
        catalog = self._reader.get()
        if catalog is None:
            return []
        listed = (_listed(e) for e in catalog.entries.values() if _is_source(e))
        return sorted((item for item in listed if item is not None), key=lambda s: s["id"])

    def writers(self, name: str) -> list[Source]:
        """Sources that declare tool `name` as a write (`at_most_once`), by catalog id."""
        catalog = self._reader.get()
        if catalog is None:
            return []
        found = []
        for entry in catalog.entries.values():
            if not _is_source(entry):
                continue
            source = Source(entry.id, entry.data["audience"], entry.data["address"], entry)
            if _is_write(source.operation(name)):
                found.append(source)
        return sorted(found, key=lambda s: s.id)

    def declared_class(self, entry_id: str, operation: str) -> str | None:
        """The `data_class_max` of reading tool `operation` of source `entry_id` (DAT-24).

        None when the catalog does not declare that reading tool of that source
        (no catalog, no such entry or tool, or a class outside the scale): the
        caller then takes the highest class of the scale.
        """
        catalog = self._reader.get()
        entry = catalog.entry(entry_id) if catalog is not None else None
        if entry is None or not _is_source(entry):
            return None
        declared = Source(entry.id, entry.data["audience"], entry.data["address"], entry)
        tool = declared.operation(operation)
        if tool is None or tool["effect"] != "read":
            return None
        try:
            return data_classes.parse(tool.get("data_class_max")).id
        except data_classes.UnknownDataClassError:
            return None

    def source(self, entry_id: str, correlation_id: str) -> Source:
        """The source `entry_id`; `source_removed` when the catalog no longer offers it."""
        catalog = self._reader.get()
        entry = catalog.entry(entry_id) if catalog is not None else None
        if entry is None or not _is_source(entry):
            raise SourceError(ErrorClass.UPSTREAM_UNAVAILABLE, "source_removed", correlation_id)
        return Source(entry.id, entry.data["audience"], entry.data["address"], entry)
