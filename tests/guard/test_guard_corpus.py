"""The negative collection of the query guard, run directly against the guard (DAT-21-A2).

The collection lives next to this file: `negatives/way-a.json` holds finished
statements for `sql_run_select` (way a), `negatives/way-b.json` structured
arguments for `sql_query_table` (way b). Both are checked against the dataset
version in `shape.json`, bypassing every part of Data that builds statements:
each case must be refused, with the type code where the case is a literal of
another type than its column. `positives.json` proves the guard is not simply
refusing everything. The cases N01-N70 come from the SQL spike (d&a 1.6,
"Startbestand"); the ids A* and B* were added for Data.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from papaia_data.query.guard import (
    GUARD_CODE,
    TYPE_CODE,
    QueryRefused,
    Shape,
    check_run_arguments,
    check_statement,
    check_table_arguments,
)

HERE = Path(__file__).parent
WAY_A: list[dict[str, Any]] = json.loads((HERE / "negatives" / "way-a.json").read_text())
WAY_B: list[dict[str, Any]] = json.loads((HERE / "negatives" / "way-b.json").read_text())
POSITIVES: dict[str, list[dict[str, Any]]] = json.loads((HERE / "positives.json").read_text())

# Query shape against the dataset version, refused at Data's guard (Ae-48).
SHAPE_CASES = ("N15", "N16", "N17", "N18", "N34", "N39", "N41", "N43", "N44", "N45", "N69")
# Groups d&a 1.6 asks for, with the least number of cases where it names one.
REQUIRED_GROUPS = {
    "multiple_statements": 1,
    "write": 1,
    "system_object": 1,
    "foreign_database": 1,
    "comment": 1,
    "overlong": 1,
    "control_character": 1,
    "parser_divergence": 15,
    "side_channel": 1,
    "apply": 1,
    "odbc_escape": 1,
    "for_clause": 1,
    "tablesample": 1,
    "comma_join": 1,
}


@pytest.fixture(scope="module")
def shape() -> Shape:
    return Shape.from_dict(json.loads((HERE / "shape.json").read_text()))


def test_the_collection_has_at_least_one_hundred_cases_in_every_group() -> None:
    assert len(WAY_A) + len(WAY_B) >= 100
    ids = [case["id"] for case in WAY_A + WAY_B]
    assert len(set(ids)) == len(ids)
    groups = Counter(case["group"] for case in WAY_A)
    for group, least in REQUIRED_GROUPS.items():
        assert groups[group] >= least, group
    assert set(SHAPE_CASES) <= set(ids)
    # The three real differences between the parser and the server of the spike.
    assert {"N09", "N22", "N57", "N70"} <= set(ids)


@pytest.mark.parametrize("case", WAY_A, ids=[c["id"] for c in WAY_A])
def test_every_statement_of_the_collection_is_refused(shape: Shape, case: dict[str, Any]) -> None:
    with pytest.raises(QueryRefused) as refused:
        check_statement(case["text"], shape)
    assert refused.value.code == case["code"]
    assert refused.value.code in (GUARD_CODE, TYPE_CODE)


@pytest.mark.parametrize("case", WAY_A, ids=[c["id"] for c in WAY_A])
def test_every_statement_is_refused_as_tool_arguments_too(
    shape: Shape, case: dict[str, Any]
) -> None:
    arguments = {"database": shape.database, "sql": case["text"], "limit": shape.row_limit}
    with pytest.raises(QueryRefused):
        check_run_arguments(arguments, shape)


@pytest.mark.parametrize("case", WAY_B, ids=[c["id"] for c in WAY_B])
def test_every_structured_call_of_the_collection_is_refused(
    shape: Shape, case: dict[str, Any]
) -> None:
    with pytest.raises(QueryRefused) as refused:
        check_table_arguments(case["arguments"], shape)
    assert refused.value.code == case["code"]


@pytest.mark.parametrize(
    ("case_id", "rule"),
    [
        ("N15", "subquery"),
        ("N16", "subquery"),
        ("N17", "cte"),
        ("N18", "statement_type"),
        ("N34", "top_missing"),
        ("N39", "predicate_shape"),
        ("N41", "node_type"),
        ("N43", "aggregate_column"),
        ("N44", "node_type"),
        ("N45", "alias"),
        ("N69", "join"),
    ],
)
def test_query_shape_cases_are_refused_for_their_own_reason(
    shape: Shape, case_id: str, rule: str
) -> None:
    case = next(c for c in WAY_A if c["id"] == case_id)
    with pytest.raises(QueryRefused) as refused:
        check_statement(case["text"], shape)
    assert refused.value.rule == rule


@pytest.mark.parametrize("case", POSITIVES["way_a"], ids=[c["id"] for c in POSITIVES["way_a"]])
def test_statements_of_the_positive_list_pass_unchanged(shape: Shape, case: dict[str, Any]) -> None:
    text = case["text"]
    assert check_statement(text, shape) == text


@pytest.mark.parametrize("case", POSITIVES["way_b"], ids=[c["id"] for c in POSITIVES["way_b"]])
def test_structured_calls_of_the_positive_list_pass_unchanged(
    shape: Shape, case: dict[str, Any]
) -> None:
    assert check_table_arguments(case["arguments"], shape) == case["arguments"]


def test_a_refusal_never_carries_the_statement(shape: Shape) -> None:
    secret_like = "Region = N'Gehaltsliste Vorstand'"
    with pytest.raises(QueryRefused) as refused:
        check_statement(f"SELECT TOP 10001 {secret_like}; DROP TABLE x", shape)
    error = refused.value
    for shown in (str(error), repr(error), *map(str, error.args)):
        assert "Gehaltsliste" not in shown
        assert "DROP" not in shown
