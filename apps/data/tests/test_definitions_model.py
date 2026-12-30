"""Checks of dataset, metric and analysis bodies (DAT-02; d&a 1.3, D-03)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from definitions_double import ANALYSIS, DATASET, METRIC, body

from papaia_data.definitions import model
from papaia_data.definitions.model import InvalidDefinition, Ref, Version


def _version(kind: model.Kind, object_id: str, content: dict[str, Any], data_class: str) -> Version:
    return Version(
        kind=kind,
        id=object_id,
        version=1,
        status=model.DRAFT,
        responsible_sub="anna",
        created_by="anna",
        created_at=datetime(2026, 11, 23, 9, 30, 0, 123456, tzinfo=UTC),
        data_class=data_class,
        content=content,
    )


@pytest.fixture
def dataset() -> Version:
    return _version("dataset", "auftraege", model.dataset_content(DATASET), "internal")


@pytest.fixture
def metric() -> Version:
    return _version("metric", "auftragswert", model.metric_content(METRIC), "internal")


def _rule(call: Any, *args: Any) -> tuple[str, str]:
    with pytest.raises(InvalidDefinition) as caught:
        call(*args)
    return caught.value.where, caught.value.rule


# --- datasets --------------------------------------------------------------------


def test_a_complete_dataset_is_accepted_with_defaults() -> None:
    content = model.dataset_content(DATASET)
    assert content["selection"]["fixed_filters"] == []
    assert content["selection"]["fields"][1]["unit"] is None
    assert content["data_class"] == "internal"


@pytest.mark.parametrize(
    ("changes", "where", "rule"),
    [
        ({"extra": 1}, "extra", "unknown_field"),
        ({"Bad Key": 1}, "<field>", "unknown_field"),
        ({"title": ""}, "title", "empty_or_padded"),
        ({"title": " Aufträge"}, "title", "empty_or_padded"),
        ({"title": "x" * 121}, "title", "too_long"),
        ({"title": "a\x00b"}, "title", "control_character"),
        ({"title": 7}, "title", "text_expected"),
        ({"synonyms": ["a", "a"]}, "synonyms", "duplicate"),
        ({"synonyms": "a"}, "synonyms", "list_expected"),
        ({"data_class": "secret"}, "data_class", "not_a_data_class"),
        ({"source": {"catalog_id": "x", "operation": "q"}}, "source.content_hash", "required"),
    ],
)
def test_dataset_rules(changes: dict[str, Any], where: str, rule: str) -> None:
    assert _rule(model.dataset_content, body(DATASET, **changes)) == (where, rule)


def test_dataset_without_title_names_the_missing_field() -> None:
    incomplete = body(DATASET)
    del incomplete["title"]
    assert _rule(model.dataset_content, incomplete) == ("title", "required")


def test_dataset_field_rules() -> None:
    fields = body(DATASET)["selection"]["fields"]
    measure = {"name": "amount", "meaning": "Betrag", "type": "decimal", "role": "measure"}
    cases = [
        ([*fields, fields[0]], ("selection.fields", "duplicate")),
        ([measure], ("selection.fields[0].unit", "required")),
        (
            [{**measure, "unit": "EUR", "type": "money"}],
            ("selection.fields[0].type", "not_allowed"),
        ),
        ([{**measure, "unit": "EUR", "name": "Amount"}], ("selection.fields[0].name", "malformed")),
        ([], ("selection.fields", "wrong_count")),
    ]
    for given, expected in cases:
        selection = {"object": "sales.orders", "fields": given}
        assert _rule(model.dataset_content, body(DATASET, selection=selection)) == expected


@pytest.mark.parametrize(
    ("source", "where"),
    [
        ({"catalog_id": "MCP", "operation": "query"}, "source.catalog_id"),
        ({"catalog_id": "mcp.mssql", "operation": "Query; drop"}, "source.operation"),
        ({"catalog_id": "mcp.mssql", "operation": "query", "content_hash": "md5:x"}, None),
    ],
)
def test_dataset_source_is_a_catalog_capability(source: dict[str, str], where: str | None) -> None:
    complete = {"content_hash": "sha256:" + "b" * 64, **source}
    found = _rule(model.dataset_content, body(DATASET, source=complete))
    assert found == (where or "source.content_hash", "malformed")


def test_dataset_fixed_filter_must_name_a_described_field() -> None:
    selection = body(DATASET)["selection"]
    selection["fixed_filters"] = [{"field": "unknown", "op": "eq", "value": 1}]
    found = _rule(model.dataset_content, body(DATASET, selection=selection))
    assert found == ("selection.fixed_filters[0].field", "unknown_field")


@pytest.mark.parametrize(
    ("item", "rule"),
    [
        ({"field": "region", "op": "like", "value": "N%"}, "not_allowed"),
        ({"field": "region", "op": "in", "value": []}, "wrong_count"),
        ({"field": "region", "op": "in", "value": "Nord"}, "list_expected"),
        ({"field": "region", "op": "eq", "value": float("nan")}, "not_finite"),
        ({"field": "region", "op": "eq", "value": None}, "text_expected"),
        ({"field": "region", "op": "eq", "value": {"sql": "1=1"}}, "text_expected"),
        ({"field": "region", "op": "eq", "value": "x", "expression": "1"}, "unknown_field"),
    ],
)
def test_filters_are_field_operator_and_value_only(item: dict[str, Any], rule: str) -> None:
    found = _rule(model.metric_content, body(METRIC, fixed_filters=[item]))
    assert found[1] == rule


# --- metrics ---------------------------------------------------------------------


def test_the_lead_metric_is_accepted(dataset: Version) -> None:
    content = model.metric_content(METRIC)
    model.check_metric(content, dataset)
    assert content["aggregate"] == "sum"
    assert content["dataset"] == {"id": "auftraege", "version": 1}


@pytest.mark.parametrize("aggregate", ["median", "SUM", "sum(order_value)", 1, None])
def test_an_aggregate_outside_the_list_is_refused(aggregate: object) -> None:
    # DAT-02-A5: no free expressions.
    assert _rule(model.metric_content, body(METRIC, aggregate=aggregate)) == (
        "aggregate",
        "not_allowed",
    )


def test_a_field_the_dataset_does_not_describe_is_refused(dataset: Version) -> None:
    # DAT-02-A5.
    content = model.metric_content(body(METRIC, field="margin"))
    assert _rule(model.check_metric, content, dataset) == ("field", "unknown_field")


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"aggregate": "sum", "field": "region"}, ("field", "not_numeric")),
        ({"aggregate": "avg", "field": None}, ("field", "required")),
        ({"aggregate": "max", "field": "region"}, ("field", "not_ordered")),
        ({"dimensions_allowed": ["order_value"]}, ("dimensions_allowed[0]", "not_a_dimension")),
        ({"dimensions_allowed": ["country"]}, ("dimensions_allowed[0]", "unknown_field")),
        (
            {"fixed_filters": [{"field": "country", "op": "eq", "value": "DE"}]},
            ("fixed_filters[0].field", "unknown_field"),
        ),
        ({"data_class": "public"}, ("data_class", "below_dataset")),
    ],
)
def test_metric_against_its_dataset(
    dataset: Version, changes: dict[str, Any], expected: tuple[str, str]
) -> None:
    content = model.metric_content(body(METRIC, **changes))
    assert _rule(model.check_metric, content, dataset) == expected


@pytest.mark.parametrize(
    ("aggregate", "field"),
    [("count", None), ("count", "customer"), ("count_distinct", "customer"), ("min", "order_date")],
)
def test_aggregates_of_the_list_on_matching_fields(
    dataset: Version, aggregate: str, field: str | None
) -> None:
    content = model.metric_content(body(METRIC, aggregate=aggregate, field=field))
    model.check_metric(content, dataset)


def test_metric_dataset_reference_is_id_and_version() -> None:
    found = _rule(model.metric_content, body(METRIC, dataset={"id": "auftraege", "version": 0}))
    assert found == ("dataset.version", "not_a_version")
    found = _rule(model.metric_content, body(METRIC, dataset={"id": "auftraege", "version": True}))
    assert found == ("dataset.version", "not_a_version")


# --- analyses --------------------------------------------------------------------


def test_the_analysis_takes_the_highest_class_of_its_metrics(
    dataset: Version, metric: Version
) -> None:
    content = model.analysis_content(ANALYSIS)
    confidential = _version("metric", "marge", {**metric.content}, "confidential")
    datasets = {Ref("auftraege", 1): dataset}
    assert model.check_analysis(content, [metric], datasets) == "internal"
    assert model.check_analysis(content, [metric, confidential], datasets) == "confidential"
    assert content["filters"][0]["viewer_changeable"] is True


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"chart": "torte"}, ("chart", "not_allowed")),
        ({"metrics": []}, ("metrics", "wrong_count")),
        (
            {"metrics": [{"id": "a", "version": 1}, {"id": "a", "version": 2}]},
            ("metrics", "duplicate"),
        ),
        ({"dimensions": ["a", "b", "c", "d"]}, ("dimensions", "wrong_count")),
        (
            {"filters": [{"field": "region", "op": "eq", "value": "N", "viewer_changeable": 1}]},
            ("filters[0].viewer_changeable", "boolean_expected"),
        ),
    ],
)
def test_analysis_rules(changes: dict[str, Any], expected: tuple[str, str]) -> None:
    assert _rule(model.analysis_content, body(ANALYSIS, **changes)) == expected


def test_analysis_dimension_must_be_allowed_by_every_metric(
    dataset: Version, metric: Version
) -> None:
    content = model.analysis_content(body(ANALYSIS, dimensions=["status"]))
    found = _rule(model.check_analysis, content, [metric], {Ref("auftraege", 1): dataset})
    assert found == ("dimensions[0]", "not_allowed")


def test_analysis_filter_must_name_a_field_of_the_datasets(
    dataset: Version, metric: Version
) -> None:
    filters = [{"field": "country", "op": "eq", "value": "DE"}]
    content = model.analysis_content(body(ANALYSIS, filters=filters))
    found = _rule(model.check_analysis, content, [metric], {Ref("auftraege", 1): dataset})
    assert found == ("filters[0].field", "unknown_field")


def test_version_document_lists_header_and_content(metric: Version) -> None:
    document = metric.to_dict()
    assert document["created_at"] == "2026-11-23T09:30:00.123Z"
    assert (document["id"], document["version"], document["status"]) == (
        "auftragswert",
        1,
        "entwurf",
    )
    assert document["aggregate"] == "sum"


@pytest.mark.parametrize("value", ["", "A", "a_b", "a" * 65, "ä", 1, "-1", "-"])
def test_object_ids_are_spoken_short_ids(value: object) -> None:
    assert _rule(model.object_id, value) == ("id", "malformed")
