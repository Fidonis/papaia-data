"""Exchange format `papaia.data-definitions/1` (DAT-36; d&a 1.14 F-D14).

Every version of every dataset and metric, without values: no result, no
sample, no connection data and no secret. A person appears only as the `sub`
of the responsible person; who created or reviewed a version stays out. Each
version carries a digest over its kind, content and class, so an import can
tell an equal version from a different one (DAT-36-A1).

Before the file leaves Data it is checked against a fixed list of fields
(DAT-36-A3): a field outside the list stops the export with `FieldNotListed`,
so a field added to a definition later is never exported unseen.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from papaia_data.archive.report import iso
from papaia_data.definitions.model import Kind, Version

FORMAT: Final = "papaia.data-definitions/1"

# The fields of the file: a mapping is a nested object, a one-element tuple a
# list of what it holds, `None` a plain value.
type _Fields = Mapping[str, Any] | tuple[Any] | None

_FILTER: Final = {"field": None, "op": None, "value": None}
_TEXTS: Final = {"title": None, "description": None, "synonyms": None}
_DATASET: Final = {
    **_TEXTS,
    "source": {"catalog_id": None, "operation": None, "content_hash": None},
    "selection": {
        "object": None,
        "fields": ({"name": None, "meaning": None, "unit": None, "type": None, "role": None},),
        "fixed_filters": (_FILTER,),
    },
}
_METRIC: Final = {
    **_TEXTS,
    "dataset": {"id": None, "version": None},
    "aggregate": None,
    "field": None,
    "fixed_filters": (_FILTER,),
    "dimensions_allowed": None,
}


def _version_fields(content: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": None,
        "version": None,
        "status": None,
        "data_class": None,
        "responsible_sub": None,
        "digest": None,
        "content": content,
    }


FIELDS: Final[Mapping[str, Any]] = {
    "format": None,
    "exported_at": None,
    "datasets": (_version_fields(_DATASET),),
    "metrics": (_version_fields(_METRIC),),
}


class FieldNotListed(ValueError):  # noqa: N818 - the export stops, nothing leaves
    """A field of the file is not on the list; `where` is its path (never its value)."""

    def __init__(self, where: str) -> None:
        super().__init__(where)
        self.where = where


def check_fields(value: object, fields: _Fields = FIELDS, where: str = "") -> None:
    """Raise `FieldNotListed` for the first field of `value` outside `fields`."""
    if fields is None:
        if isinstance(value, dict):
            raise FieldNotListed(where or "/")
        if isinstance(value, list):
            for item in value:
                check_fields(item, None, f"{where}[]")
        return
    if isinstance(fields, tuple):
        if not isinstance(value, list):
            raise FieldNotListed(where or "/")
        for item in value:
            check_fields(item, fields[0], f"{where}[]")
        return
    if not isinstance(value, dict):
        raise FieldNotListed(where or "/")
    for key, item in value.items():
        if key not in fields:
            raise FieldNotListed(f"{where}.{key}" if isinstance(key, str) else where)
        check_fields(item, fields[key], f"{where}.{key}")


def digest(kind: Kind, content: Mapping[str, Any], data_class: str) -> str:
    """SHA-256 over kind, content and class in a fixed JSON form."""
    canonical = json.dumps(
        {"kind": kind, "content": content, "data_class": data_class},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _entry(version: Version) -> dict[str, Any]:
    content = {k: v for k, v in version.content.items() if k != "data_class"}
    return {
        "id": version.id,
        "version": version.version,
        "status": version.status,
        "data_class": version.data_class,
        "responsible_sub": version.responsible_sub,
        "digest": digest(version.kind, content, version.data_class),
        "content": content,
    }


def document(
    datasets: list[Version], metrics: list[Version], exported_at: datetime
) -> dict[str, Any]:
    """The checked file; `FieldNotListed` when anything outside the list would leave."""
    built = {
        "format": FORMAT,
        "exported_at": iso(exported_at),
        "datasets": [_entry(v) for v in sorted(datasets, key=lambda v: (v.id, v.version))],
        "metrics": [_entry(v) for v in sorted(metrics, key=lambda v: (v.id, v.version))],
    }
    check_fields(built)
    return built
