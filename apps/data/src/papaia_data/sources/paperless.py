"""The archive as reference source: documents counted per document type (DAT-10; d&a 1.5).

Way b of d&a 1.5: the archive's tool server answers pages of the documents the
person may see (`search_documents`, ordered by id, `PAGE_SIZE` per page, the
server's own cap) and the document types the person may see
(`list_document_types`). Data counts over all pages, up to the row limit, with
the person's exchanged token; the archive decides every right. A document whose
type the person may not see counts without the type's name.

Only the tools the catalog entry declares are called, with arguments checked
against the declared input schema (`SourceGateway`). Every answer is checked
for its shape before it counts; an answer outside the shape is a changed
source. A total above the row limit gives no number (`result_incomplete`), an
archive that changes between two pages gives none either
(`source_changed_while_reading`). The row limit is the smaller of `ROW_LIMIT`
and the limit the source's protection sets (d&a 1.7).

A sample (`sample_documents`) is a reading of its own: the archive is asked
for pages of `limit` documents and the reading stops as soon as `limit`
documents pass the filters, so the source gives no more than the sample needs
(d&a 1.8, way b). It counts nothing and gives rows also where a count would
stop at the row limit.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from papaia_kit.errors import ErrorClass

from papaia_data.authz import Caller
from papaia_data.sources.errors import SourceError
from papaia_data.sources.gateway import SourceGateway
from papaia_data.sources.results import (
    ROW_LIMIT,
    Count,
    Group,
    Run,
    admitted,
    changed,
    check_dimension,
    check_filters,
    count_value,
)

DIMENSION: Final = "document_type"
SEARCH: Final = "search_documents"
TYPES: Final = "list_document_types"
# The archive's tool server clamps every page to 100 documents.
PAGE_SIZE: Final = 100
SAMPLE_SIZE: Final = 10
MAX_QUERY: Final = 200
MAX_NAME: Final = 128
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _is_id(raw: object) -> bool:
    return isinstance(raw, int) and not isinstance(raw, bool) and raw > 0


def _name(raw: object, cid: str) -> str:
    if not isinstance(raw, str) or len(raw) > MAX_NAME or _CONTROL.search(raw):
        raise changed(cid)
    return raw


def check_query(query: object, cid: str) -> str | None:
    """`None` or the archive's full-text search: one line, at most `MAX_QUERY` characters."""
    if query is None:
        return None
    if (
        not isinstance(query, str)
        or not query.strip()
        or len(query) > MAX_QUERY
        or _CONTROL.search(query)
    ):
        raise SourceError(ErrorClass.INVALID_INPUT, "query", cid)
    return query


def _page(body: Mapping[str, Any], cid: str) -> tuple[int, Sequence[Any], bool]:
    """Total, documents and whether another page follows."""
    total = count_value(body.get("count"), cid)
    results = body.get("results")
    following = body.get("next")
    if not isinstance(results, list) or len(results) > PAGE_SIZE:
        raise changed(cid)
    if not (following is None or isinstance(following, str)):
        raise changed(cid)
    return total, results, following is not None


def _types(run: Run, cid: str) -> dict[int, str]:
    """Id to name of the document types the person may see."""
    _, results, following = _page(run.read(TYPES, {}), cid)
    if following:
        # More types than one answer holds: names would be missing, so no number.
        raise run.incomplete()
    names: dict[int, str] = {}
    for item in results:
        if not isinstance(item, Mapping) or not _is_id(item.get("id")):
            raise changed(cid)
        names[item["id"]] = _name(item.get("name"), cid)
    return names


def _document(raw: object, cid: str) -> tuple[int, int | None, str]:
    if not isinstance(raw, Mapping) or not _is_id(raw.get("id")):
        raise changed(cid)
    kind = raw.get("document_type")
    if not (kind is None or _is_id(kind)):
        raise changed(cid)
    return raw["id"], kind, _name(raw.get("title"), cid)


class PaperlessReader:
    """Counts documents of an archive entry of the catalog as the calling person."""

    def __init__(self, gateway: SourceGateway, *, row_limit: int = ROW_LIMIT) -> None:
        self._gateway = gateway
        self._row_limit = row_limit

    def _limit(self, entry_id: str) -> int:
        return min(self._row_limit, self._gateway.row_limit(entry_id))

    def sample_documents(
        self,
        caller: Caller,
        entry_id: str,
        *,
        filters: object = (),
        query: object = None,
        limit: int = SAMPLE_SIZE,
    ) -> tuple[dict[str, Any], ...]:
        """At most `limit` documents the person sees that pass the filters, by id."""
        cid = caller.correlation_id
        selected = check_filters(filters, DIMENSION, cid)
        text = check_query(query, cid)
        run = Run(self._gateway, caller, entry_id)
        names = _types(run, cid)
        size = min(limit, PAGE_SIZE)
        row_limit = self._limit(entry_id)
        sample: list[dict[str, Any]] = []
        page = 1
        while len(sample) < limit and run.rows < row_limit:
            arguments: dict[str, Any] = {"page": page, "page_size": size, "ordering": "id"}
            if text is not None:
                arguments["query"] = text
            _, results, following = _page(run.read(SEARCH, arguments), cid)
            for raw in results:
                number, kind, title = _document(raw, cid)
                run.rows += 1
                name = names.get(kind) if kind is not None else None
                if admitted(selected, name) and len(sample) < limit:
                    sample.append({"id": number, "title": title, DIMENSION: name})
            if not following or not results:
                break
            page += 1
        return tuple(sample)

    def count_documents(
        self,
        caller: Caller,
        entry_id: str,
        *,
        dimension: object = None,
        filters: object = (),
        query: object = None,
    ) -> Count:
        """The number of documents the person sees, optionally per document type.

        `filters` select by the name of the document type (`eq`, `ne`, `in`);
        `query` is the archive's full-text search. The sample holds the first
        `SAMPLE_SIZE` counted documents by id.
        """
        cid = caller.correlation_id
        grouped = check_dimension(dimension, DIMENSION, cid)
        selected = check_filters(filters, DIMENSION, cid)
        text = check_query(query, cid)
        run = Run(self._gateway, caller, entry_id)
        row_limit = self._limit(entry_id)
        names = _types(run, cid)
        counts: dict[str | None, int] = {}
        sample: list[dict[str, Any]] = []
        seen: set[int] = set()
        expected: int | None = None
        page = 1
        while True:
            arguments: dict[str, Any] = {"page": page, "page_size": PAGE_SIZE, "ordering": "id"}
            if text is not None:
                arguments["query"] = text
            total, results, following = _page(run.read(SEARCH, arguments), cid)
            if total > row_limit:
                raise run.incomplete()
            if expected is None:
                expected = total
            if total != expected:
                raise SourceError(ErrorClass.CONFLICT, "source_changed_while_reading", cid)
            for raw in results:
                number, kind, title = _document(raw, cid)
                if number in seen:
                    raise SourceError(ErrorClass.CONFLICT, "source_changed_while_reading", cid)
                seen.add(number)
                run.rows += 1
                name = names.get(kind) if kind is not None else None
                if not admitted(selected, name):
                    continue
                counts[name] = counts.get(name, 0) + 1
                if len(sample) < SAMPLE_SIZE:
                    sample.append({"id": number, "title": title, DIMENSION: name})
            if not following:
                break
            if not results or len(seen) >= expected:
                raise SourceError(ErrorClass.CONFLICT, "source_changed_while_reading", cid)
            page += 1
        if len(seen) != expected:
            raise SourceError(ErrorClass.CONFLICT, "source_changed_while_reading", cid)
        groups = (
            tuple(Group(value, counts[value]) for value in sorted(counts, key=_order))
            if grouped
            else ()
        )
        return Count(
            total=sum(counts.values()),
            dimension=grouped,
            groups=groups,
            sample=tuple(sample),
            provenance=run.provenance(),
        )


def _order(value: str | None) -> tuple[bool, str]:
    """Named groups by name, the group without a visible name last."""
    return (value is None, value or "")
