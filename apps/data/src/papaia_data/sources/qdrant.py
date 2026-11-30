"""The collection store as reference source: entries counted per collection (DAT-11; d&a 1.5).

The tool server lists only the collections the person may read
(`list_collections`) and answers the size of one collection only to a person
with read access (`get_collection_info`). Data asks for the size of each listed
collection that passes the filters, with the person's exchanged token; a
collection the person may not read is never asked for. A selection that leaves
no readable collection answers "no access in the source"
(`forbidden_or_not_found`, DAT-06-A3), the same answer whether the collection
exists or not.

The sample of a collection reading (`sample_collections`) names the readable
collections that pass the filters, at most `limit`, from one call of
`list_collections`; it holds no entry of a collection, since the tool server
reads none.

Ü-3 of the specification: `points_count` is the size of the whole collection.
Collections whose entries carry rules per entry are therefore not a dataset of
the first release; operators admit only collections without such rules
(module README).
"""

from __future__ import annotations

import re
from typing import Any, Final

from papaia_kit.errors import ErrorClass

from papaia_data.authz import Caller
from papaia_data.sources.errors import SourceError
from papaia_data.sources.gateway import SourceGateway
from papaia_data.sources.results import (
    Count,
    Group,
    Run,
    admitted,
    changed,
    check_dimension,
    check_filters,
    count_value,
)

DIMENSION: Final = "collection"
LIST: Final = "list_collections"
INFO: Final = "get_collection_info"
MAX_COLLECTIONS: Final = 200
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")


def _names(run: Run, cid: str) -> list[str]:
    names = run.read(LIST, {}).get("collections")
    if not isinstance(names, list):
        raise changed(cid)
    if len(names) > MAX_COLLECTIONS:
        raise run.incomplete()
    if not all(isinstance(n, str) and _NAME.fullmatch(n) for n in names):
        raise changed(cid)
    if len(set(names)) != len(names):
        raise changed(cid)
    return sorted(names)


class QdrantReader:
    """Counts the entries of the collections of a catalog entry as the calling person."""

    def __init__(self, gateway: SourceGateway) -> None:
        self._gateway = gateway

    def sample_collections(
        self, caller: Caller, entry_id: str, *, filters: object = (), limit: int
    ) -> tuple[dict[str, Any], ...]:
        """At most `limit` collections the person may read that pass the filters, by name."""
        cid = caller.correlation_id
        selected = check_filters(filters, DIMENSION, cid)
        run = Run(self._gateway, caller, entry_id)
        chosen = [name for name in _names(run, cid) if admitted(selected, name)]
        if not chosen:
            raise SourceError(ErrorClass.FORBIDDEN_OR_NOT_FOUND, "no_readable_collection", cid)
        return tuple({DIMENSION: name} for name in chosen[:limit])

    def count_entries(
        self, caller: Caller, entry_id: str, *, dimension: object = None, filters: object = ()
    ) -> Count:
        """The number of entries in the collections the person may read, optionally per collection.

        `filters` select by collection name (`eq`, `ne`, `in`).
        """
        cid = caller.correlation_id
        grouped = check_dimension(dimension, DIMENSION, cid)
        selected = check_filters(filters, DIMENSION, cid)
        run = Run(self._gateway, caller, entry_id)
        chosen = [name for name in _names(run, cid) if admitted(selected, name)]
        if not chosen:
            raise SourceError(ErrorClass.FORBIDDEN_OR_NOT_FOUND, "no_readable_collection", cid)
        counts = {
            name: count_value(run.read(INFO, {"collection": name}).get("points_count"), cid)
            for name in chosen
        }
        run.rows = len(chosen)
        return Count(
            total=sum(counts.values()),
            dimension=grouped,
            groups=tuple(Group(name, counts[name]) for name in chosen) if grouped else (),
            sample=(),
            provenance=run.provenance(),
        )
