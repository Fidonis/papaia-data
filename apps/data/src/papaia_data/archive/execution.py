"""Fresh execution of an analysis version for its proof report (d&a 1.13).

The numbers of a report are never taken from a cache or a client: they are
read again, at the time of the report, with the exchanged token of the acting
person (F-D05, F-D09). This release executes analyses over the reference
sources of DAT-10 and DAT-11: a metric `count` on a dataset that reads the
archive (`search_documents`) or the collections (`list_collections`), at most
one dimension (the source's own) and filters `eq`, `ne`, `in` on it. Anything
else is refused as `NotExecutable` before any call, so a report never shows a
number that was computed differently from the analysis.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from papaia_data.authz import Caller
from papaia_data.definitions.model import Version
from papaia_data.sources import (
    Count,
    PaperlessReader,
    QdrantReader,
    SourceGateway,
    paperless,
    qdrant,
)

READ_OPERATORS: Final = ("eq", "ne", "in")


class NotExecutable(Exception):  # noqa: N818 - answered as 422
    """The analysis needs an execution this release does not offer; `rule` names why."""

    def __init__(self, rule: str) -> None:
        super().__init__(rule)
        self.rule = rule


@dataclass(frozen=True)
class MetricResult:
    """The fresh count of one metric of the analysis, with what was asked."""

    metric: Version
    dataset: Version
    dimension: str | None
    filters: tuple[dict[str, Any], ...]
    count: Count


type Counter = Callable[..., Count]


class ReferenceExecution:
    """Counts the metrics of an analysis in the reference sources as the person."""

    def __init__(self, gateway: SourceGateway) -> None:
        documents = PaperlessReader(gateway)
        entries = QdrantReader(gateway)
        # The reading tool a dataset names -> the source's dimension and counter.
        self._readers: dict[str, tuple[str, Counter]] = {
            paperless.SEARCH: (paperless.DIMENSION, documents.count_documents),
            qdrant.LIST: (qdrant.DIMENSION, entries.count_entries),
        }

    def plan(
        self, analysis: Version, metrics: Sequence[tuple[Version, Version]]
    ) -> list[tuple[Version, Version, str | None, tuple[dict[str, Any], ...]]]:
        """Dimension and filters per metric; `NotExecutable` before any call."""
        planned = []
        dimensions = analysis.content["dimensions"]
        for metric, dataset in metrics:
            if metric.content["aggregate"] != "count" or metric.content["field"] is not None:
                raise NotExecutable("aggregate")
            reader = self._readers.get(dataset.content["source"]["operation"])
            if reader is None:
                raise NotExecutable("source")
            own = reader[0]
            if len(dimensions) > 1 or (dimensions and dimensions[0] != own):
                raise NotExecutable("dimension")
            filters = []
            for item in (
                *dataset.content["selection"]["fixed_filters"],
                *metric.content["fixed_filters"],
                *analysis.content["filters"],
            ):
                if item["field"] != own or item["op"] not in READ_OPERATORS:
                    raise NotExecutable("filter")
                filters.append({"field": own, "operator": item["op"], "value": item["value"]})
            planned.append((metric, dataset, dimensions[0] if dimensions else None, tuple(filters)))
        return planned

    def run(
        self, caller: Caller, analysis: Version, metrics: Sequence[tuple[Version, Version]]
    ) -> tuple[MetricResult, ...]:
        """Every metric counted now with the person's token (`SourceError` on refusal)."""
        results = []
        for metric, dataset, dimension, filters in self.plan(analysis, metrics):
            source = dataset.content["source"]
            _, counter = self._readers[source["operation"]]
            count = counter(
                caller, source["catalog_id"], dimension=dimension, filters=list(filters)
            )
            results.append(MetricResult(metric, dataset, dimension, filters, count))
        return tuple(results)
