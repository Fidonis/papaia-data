"""Datasets, metrics and analyses as named, versioned objects (DAT-02; d&a 1.3, architecture D-03).

A request body is checked here before anything is stored: every field for type,
length and form, unknown fields refused. Nothing in a definition is an
expression: a metric names one aggregate of the fixed list over one field that
its dataset describes, filters are field, operator and value. A failed check
raises `InvalidDefinition` naming the field and the rule, never the value.

Two steps per kind: `*_content` checks the body on its own; `check_metric` and
`check_analysis` check it against the versions it refers to.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from papaia_kit import data_classes

type Kind = Literal["dataset", "metric", "analysis"]
type Content = dict[str, Any]

KINDS: Final[tuple[Kind, ...]] = ("dataset", "metric", "analysis")
AGGREGATES: Final = ("count", "count_distinct", "sum", "avg", "min", "max")
FIELD_TYPES: Final = ("string", "integer", "decimal", "date", "timestamp", "boolean")
FIELD_ROLES: Final = ("dimension", "measure", "time")
OPERATORS: Final = ("eq", "ne", "lt", "le", "gt", "ge", "in")
CHARTS: Final = ("kachel", "balken", "linie", "tabelle")
# Review states of d&a 1.4; a new version always starts as a draft (DAT-03-A3).
DRAFT: Final = "entwurf"
REVIEWED: Final = "geprueft"
OUTDATED: Final = "veraltet"
WITHDRAWN: Final = "zurueckgezogen"
STATUSES: Final = (DRAFT, REVIEWED, OUTDATED, WITHDRAWN)
MAX_VERSION: Final = 2_147_483_647

# The audit format takes no object id that starts with a hyphen (kit audit.v1, `object_ref`).
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_FIELD = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_OBJECT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}(?:\.[A-Za-z_][A-Za-z0-9_]{0,62}){0,2}")
_CATALOG_ID = re.compile(r"[a-z0-9][a-z0-9_-]*(?:\.[a-z0-9][a-z0-9_-]*)*")
_OPERATION = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")
_CONTENT_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_NUMERIC: Final = frozenset({"integer", "decimal"})
_ORDERED: Final = frozenset({"integer", "decimal", "date", "timestamp"})
_GROUPING: Final = frozenset({"dimension", "time"})
_MAX_TITLE = 120
_MAX_DESCRIPTION = 2000
_MAX_SYNONYM = 60
_MAX_SYNONYMS = 20
_MAX_MEANING = 200
_MAX_UNIT = 32
_MAX_FIELDS = 200
_MAX_FILTERS = 20
_MAX_IN_VALUES = 50
_MAX_VALUE = 200
_MAX_DIMENSIONS = 20
_MAX_ANALYSIS_DIMENSIONS = 3
_MAX_METRICS = 10


class InvalidDefinition(ValueError):  # noqa: N818 - answered as 422, named for the API
    """A definition breaks a rule; `where` is the field path, `rule` a fixed word."""

    def __init__(self, where: str, rule: str) -> None:
        super().__init__(f"{where}: {rule}")
        self.where = where
        self.rule = rule


@dataclass(frozen=True)
class Ref:
    """Kind, id and version of one stored version."""

    id: str
    version: int


@dataclass(frozen=True)
class Version:
    """One stored, unchangeable version of a definition."""

    kind: Kind
    id: str
    version: int
    status: str
    responsible_sub: str
    created_by: str
    created_at: datetime
    data_class: str
    content: Content
    # The review (DAT-03-A2): who set "geprueft" and when; kept for "veraltet".
    # `self_review` marks a review by the creator while four eyes were off (A6).
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    self_review: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "version": self.version,
            "status": self.status,
            "responsible_sub": self.responsible_sub,
            "created_by": self.created_by,
            "created_at": _iso(self.created_at),
            "reviewed_by": self.reviewed_by,
            "reviewed_at": None if self.reviewed_at is None else _iso(self.reviewed_at),
            "self_reviewed": self.self_review,
            "data_class": self.data_class,
            **self.content,
        }


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


# --- primitive checks ---------------------------------------------------------


def _object(value: object, where: str, required: set[str], optional: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InvalidDefinition(where, "object_expected")
    for key in value:
        if key not in required | optional:
            # The key is the client's text; only a well-formed one is named.
            shown = key if isinstance(key, str) and _FIELD.fullmatch(key) else "<field>"
            raise InvalidDefinition(f"{where}.{shown}".lstrip("."), "unknown_field")
    for key in sorted(required):
        if key not in value:
            raise InvalidDefinition(f"{where}.{key}".lstrip("."), "required")
    return value


def _text(value: object, where: str, limit: int, *, empty: bool = False) -> str:
    if not isinstance(value, str):
        raise InvalidDefinition(where, "text_expected")
    if value != value.strip() or (not value and not empty):
        raise InvalidDefinition(where, "empty_or_padded")
    if len(value) > limit:
        raise InvalidDefinition(where, "too_long")
    if _CONTROL.search(value):
        raise InvalidDefinition(where, "control_character")
    return value


def _pattern(value: object, where: str, pattern: re.Pattern[str], limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or not pattern.fullmatch(value):
        raise InvalidDefinition(where, "malformed")
    return value


def _choice(value: object, where: str, allowed: Sequence[str]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise InvalidDefinition(where, "not_allowed")
    return value


def _list(value: object, where: str, limit: int, *, minimum: int = 0) -> list[Any]:
    if not isinstance(value, list):
        raise InvalidDefinition(where, "list_expected")
    if not minimum <= len(value) <= limit:
        raise InvalidDefinition(where, "wrong_count")
    return value


def _unique(items: Sequence[object], where: str) -> None:
    if len(set(map(repr, items))) != len(items):
        raise InvalidDefinition(where, "duplicate")


def _version(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_VERSION:
        raise InvalidDefinition(where, "not_a_version")
    return value


def object_id(value: object, where: str = "id") -> str:
    """A spoken short id `^[a-z0-9-]{1,64}$` (d&a 1.3) that starts with a letter or digit."""
    return _pattern(value, where, _ID, 64)


def version_number(value: object, where: str = "version") -> int:
    return _version(value, where)


def review_status(body: object) -> str:
    """The status a review body asks for: `{"status": <geprueft|veraltet|zurueckgezogen>}`."""
    checked = _object(body, "", {"status"}, set())
    status = checked["status"]
    if type(status) is not str or status not in STATUSES[1:]:
        raise InvalidDefinition("status", "not_a_status")
    return status


def _data_class(value: object, where: str) -> str:
    try:
        return data_classes.parse(value).id
    except data_classes.UnknownDataClassError:
        raise InvalidDefinition(where, "not_a_data_class") from None


def _scalar(value: object, where: str) -> str | int | float | bool:
    if isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidDefinition(where, "not_finite")
        return value
    return _text(value, where, _MAX_VALUE, empty=True)


def _ref(value: object, where: str) -> Ref:
    body = _object(value, where, {"id", "version"}, set())
    return Ref(object_id(body["id"], f"{where}.id"), _version(body["version"], f"{where}.version"))


def _texts(body: Mapping[str, Any]) -> Content:
    synonyms = [
        _text(s, f"synonyms[{i}]", _MAX_SYNONYM)
        for i, s in enumerate(_list(body.get("synonyms", []), "synonyms", _MAX_SYNONYMS))
    ]
    _unique(synonyms, "synonyms")
    return {
        "title": _text(body["title"], "title", _MAX_TITLE),
        "description": _text(
            body.get("description", ""), "description", _MAX_DESCRIPTION, empty=True
        ),
        "synonyms": synonyms,
    }


def _filter(value: object, where: str, *, viewer: bool) -> dict[str, Any]:
    keys = {"field", "op", "value"}
    item = _object(value, where, keys, {"viewer_changeable"} if viewer else set())
    op = _choice(item["op"], f"{where}.op", OPERATORS)
    if op == "in":
        values = _list(item["value"], f"{where}.value", _MAX_IN_VALUES, minimum=1)
        checked: object = [_scalar(v, f"{where}.value[{i}]") for i, v in enumerate(values)]
    else:
        checked = _scalar(item["value"], f"{where}.value")
    result: dict[str, Any] = {
        "field": _pattern(item["field"], f"{where}.field", _FIELD, 63),
        "op": op,
        "value": checked,
    }
    if viewer:
        changeable = item.get("viewer_changeable", False)
        if not isinstance(changeable, bool):
            raise InvalidDefinition(f"{where}.viewer_changeable", "boolean_expected")
        result["viewer_changeable"] = changeable
    return result


def _filters(value: object, where: str, *, viewer: bool = False) -> list[dict[str, Any]]:
    items = _list(value, where, _MAX_FILTERS)
    return [_filter(item, f"{where}[{i}]", viewer=viewer) for i, item in enumerate(items)]


_TEXTS = {"title"}, {"description", "synonyms"}


# --- datasets -------------------------------------------------------------------


def dataset_content(body: Mapping[str, Any]) -> Content:
    """The content of a dataset version: a capability of a catalog entry plus a selection."""
    required, optional = _TEXTS
    _object(body, "", required | {"source", "selection"}, optional | {"data_class"})
    source = _object(body["source"], "source", {"catalog_id", "operation", "content_hash"}, set())
    selection = _object(body["selection"], "selection", {"object", "fields"}, {"fixed_filters"})
    fields: list[dict[str, Any]] = []
    for i, raw in enumerate(_list(selection["fields"], "selection.fields", _MAX_FIELDS, minimum=1)):
        where = f"selection.fields[{i}]"
        item = _object(raw, where, {"name", "meaning", "type", "role"}, {"unit"})
        role = _choice(item["role"], f"{where}.role", FIELD_ROLES)
        unit = item.get("unit")
        if unit is not None:
            unit = _text(unit, f"{where}.unit", _MAX_UNIT)
        elif role == "measure":
            # A measure without a unit cannot be read correctly (d&a 1.3, UXA-P05).
            raise InvalidDefinition(f"{where}.unit", "required")
        fields.append(
            {
                "name": _pattern(item["name"], f"{where}.name", _FIELD, 63),
                "meaning": _text(item["meaning"], f"{where}.meaning", _MAX_MEANING),
                "unit": unit,
                "type": _choice(item["type"], f"{where}.type", FIELD_TYPES),
                "role": role,
            }
        )
    names = [f["name"] for f in fields]
    _unique(names, "selection.fields")
    fixed = _filters(selection.get("fixed_filters", []), "selection.fixed_filters")
    _known_fields(fixed, set(names), "selection.fixed_filters")
    return {
        **_texts(body),
        "source": {
            "catalog_id": _pattern(source["catalog_id"], "source.catalog_id", _CATALOG_ID, 128),
            "operation": _pattern(source["operation"], "source.operation", _OPERATION, 64),
            "content_hash": _pattern(
                source["content_hash"], "source.content_hash", _CONTENT_HASH, 71
            ),
        },
        "selection": {
            "object": _pattern(selection["object"], "selection.object", _OBJECT, 192),
            "fields": fields,
            "fixed_filters": fixed,
        },
        # Without a class the dataset takes the floor of its source (`check_dataset`).
        "data_class": (
            _data_class(body["data_class"], "data_class") if "data_class" in body else None
        ),
    }


class ClassTooLow(InvalidDefinition):
    """The class of a dataset is below the class its source declares (DAT-24-A1)."""

    def __init__(self) -> None:
        super().__init__("data_class", "below_source")


def check_dataset(content: Content, declared: str | None) -> str:
    """The class of a dataset version against the class its source declares (DAT-24).

    `declared` is the `data_class_max` of the source's reading tool in the
    catalog; a tool without one counts as the highest class of the scale (A2).
    A dataset without a class takes that floor; one below it is refused (A1).
    Returns the class and writes it into the content.
    """
    floor = data_classes.highest() if declared is None else data_classes.parse(declared)
    given = content["data_class"]
    if given is None:
        content["data_class"] = floor.id
    elif data_classes.parse(given) < floor:
        raise ClassTooLow
    return str(content["data_class"])


def _known_fields(filters: Sequence[Mapping[str, Any]], names: set[str], where: str) -> None:
    for i, item in enumerate(filters):
        if item["field"] not in names:
            raise InvalidDefinition(f"{where}[{i}].field", "unknown_field")


def _fields(dataset: Version) -> dict[str, Mapping[str, Any]]:
    return {f["name"]: f for f in dataset.content["selection"]["fields"]}


# --- metrics --------------------------------------------------------------------


def metric_content(body: Mapping[str, Any]) -> Content:
    """The content of a metric version, checked on its own."""
    required, optional = _TEXTS
    keys = {"dataset", "aggregate", "data_class"}
    _object(body, "", required | keys, optional | {"field", "fixed_filters", "dimensions_allowed"})
    field = body.get("field")
    dimensions = [
        _pattern(d, f"dimensions_allowed[{i}]", _FIELD, 63)
        for i, d in enumerate(
            _list(body.get("dimensions_allowed", []), "dimensions_allowed", _MAX_DIMENSIONS)
        )
    ]
    _unique(dimensions, "dimensions_allowed")
    dataset = _ref(body["dataset"], "dataset")
    return {
        **_texts(body),
        "dataset": {"id": dataset.id, "version": dataset.version},
        "aggregate": _choice(body["aggregate"], "aggregate", AGGREGATES),
        "field": None if field is None else _pattern(field, "field", _FIELD, 63),
        "fixed_filters": _filters(body.get("fixed_filters", []), "fixed_filters"),
        "dimensions_allowed": dimensions,
        "data_class": _data_class(body["data_class"], "data_class"),
    }


def check_metric(content: Content, dataset: Version) -> None:
    """The metric against the dataset version it is built on (DAT-02-A5)."""
    fields = _fields(dataset)
    aggregate, name = content["aggregate"], content["field"]
    if name is None:
        if aggregate != "count":
            raise InvalidDefinition("field", "required")
    elif name not in fields:
        raise InvalidDefinition("field", "unknown_field")
    else:
        kind = fields[name]["type"]
        if aggregate in ("sum", "avg") and kind not in _NUMERIC:
            raise InvalidDefinition("field", "not_numeric")
        if aggregate in ("min", "max") and kind not in _ORDERED:
            raise InvalidDefinition("field", "not_ordered")
    for i, dimension in enumerate(content["dimensions_allowed"]):
        if dimension not in fields:
            raise InvalidDefinition(f"dimensions_allowed[{i}]", "unknown_field")
        if fields[dimension]["role"] not in _GROUPING:
            raise InvalidDefinition(f"dimensions_allowed[{i}]", "not_a_dimension")
    _known_fields(content["fixed_filters"], set(fields), "fixed_filters")
    if data_classes.parse(content["data_class"]) < data_classes.parse(dataset.data_class):
        # At least the class of the dataset (d&a 1.3).
        raise InvalidDefinition("data_class", "below_dataset")


# --- analyses -------------------------------------------------------------------


def analysis_content(body: Mapping[str, Any]) -> Content:
    """The content of an analysis version, checked on its own."""
    required, optional = _TEXTS
    _object(body, "", required | {"metrics", "chart"}, optional | {"dimensions", "filters"})
    metrics = [
        _ref(m, f"metrics[{i}]")
        for i, m in enumerate(_list(body["metrics"], "metrics", _MAX_METRICS, minimum=1))
    ]
    _unique([m.id for m in metrics], "metrics")
    dimensions = [
        _pattern(d, f"dimensions[{i}]", _FIELD, 63)
        for i, d in enumerate(
            _list(body.get("dimensions", []), "dimensions", _MAX_ANALYSIS_DIMENSIONS)
        )
    ]
    _unique(dimensions, "dimensions")
    return {
        **_texts(body),
        "metrics": [{"id": m.id, "version": m.version} for m in metrics],
        "dimensions": dimensions,
        "filters": _filters(body.get("filters", []), "filters", viewer=True),
        "chart": _choice(body["chart"], "chart", CHARTS),
    }


def check_analysis(
    content: Content, metrics: Sequence[Version], datasets: Mapping[Ref, Version]
) -> str:
    """The analysis against its metric versions; returns its data class (the highest)."""
    for i, dimension in enumerate(content["dimensions"]):
        if any(dimension not in m.content["dimensions_allowed"] for m in metrics):
            raise InvalidDefinition(f"dimensions[{i}]", "not_allowed")
    names: set[str] = set()
    for metric in metrics:
        names |= set(_fields(datasets[Ref(**metric.content["dataset"])]))
    _known_fields(content["filters"], names, "filters")
    return data_classes.highest_of(m.data_class for m in metrics).id


def dataset_refs(content: Content) -> list[Ref]:
    return [Ref(**content["dataset"])]


def metric_refs(content: Content) -> list[Ref]:
    return [Ref(**m) for m in content["metrics"]]
