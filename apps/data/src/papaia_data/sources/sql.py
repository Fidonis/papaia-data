"""SQL Server as reference source through the SQL tool server, way a (DAT-12; d&a 1.5, 1.6, 1.18).

One metric of a dataset version is read as the calling person in two calls
through the source gateway, each with the person's exchanged token and one
audit row:

1. `sql_describe_object` lists the columns the person may read, with their
   types. A column the metric needs that is missing there gives "no access"
   before any statement is sent, so there is never a partial number
   (DAT-12-A3); an object that is not permitted reads exactly like one that
   does not exist (DAT-12-A4).
2. `sql_run_select` runs exactly one reading statement. It is built as a
   syntax tree, never by joining strings: identifiers only from the dataset
   version as the source spells them, aggregates from the fixed list, every
   filter value a literal of the column's own type (`N'..'` only for
   `nvarchar`/`nchar`, `'..'` only for `varchar`/`char`, ISO dates), no
   expression on the column side, `TOP` = row limit + 1 (d&a 1.6, 1.7). The
   statement sent is the one returned for the provenance, byte for byte.
   The gateway sends it only after the query guard, a module of its own,
   passed it against the shape of the dataset version (DAT-21).

Way a reaches objects with a native row-level security policy, so it runs
only against a server that enforces the predicate form on them (strict mode,
RE-60): the catalog entry must come from `mssql-mcp-rbac` in a release that
has it. Way b (`sql_query_table`) is not offered here (E-26).

The source decides with the person's rights; a refusal of its guard reaches
the person as the kit's fixed text of the class, never the source's text.
Nothing of a result is stored (F-D09).
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final

from papaia_kit.errors import ErrorClass
from sqlglot import exp

from papaia_data.authz import Caller
from papaia_data.definitions.model import Version
from papaia_data.query.guard import Column, Shape
from papaia_data.sources.errors import SourceError
from papaia_data.sources.gateway import SourceGateway

log = logging.getLogger("papaia_data.sources")

RUN_TOOL: Final = "sql_run_select"
DESCRIBE_TOOL: Final = "sql_describe_object"
ROW_LIMIT: Final = 10_000
# The first release of the SQL tool server that enforces the predicate form
# on objects with native row-level security and opens free SQL only to the
# clients of Data (strict mode, RE-60).
STRICT_PROVIDER: Final = "mssql-mcp-rbac"
STRICT_SINCE: Final = (0, 1, 0)
MAX_DIMENSIONS: Final = 3
MAX_FILTERS: Final = 20
MAX_IN_VALUES: Final = 100
MAX_TEXT: Final = 200
MAX_STATEMENT: Final = 8000
MAX_COLUMNS: Final = 1024

_RELEASE = re.compile(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_DATABASE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
_TYPE = re.compile(r"([a-z0-9]{1,32})(\([0-9a-z, ]{1,16}\))?")
_NUMBER = re.compile(r"-?[0-9]{1,38}(\.[0-9]{1,38})?")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MOMENT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")
# Control, bidi and zero-width characters never enter a statement (d&a 1.6).
_HIDDEN = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_SYSTEM_SCHEMAS: Final = frozenset({"sys", "information_schema"})

_INTEGERS: Final = {
    "tinyint": (0, 255),
    "smallint": (-(2**15), 2**15 - 1),
    "int": (-(2**31), 2**31 - 1),
    "bigint": (-(2**63), 2**63 - 1),
}
_DECIMALS: Final = frozenset({"decimal", "numeric", "money", "smallmoney", "float", "real"})
_NATIONAL: Final = frozenset({"nvarchar", "nchar"})
_TEXT: Final = frozenset({"varchar", "char"})
_STAMPS: Final = {
    "datetime": (datetime(1753, 1, 1), datetime(9999, 12, 31, 23, 59, 59)),
    "datetime2": (datetime(1, 1, 1), datetime(9999, 12, 31, 23, 59, 59)),
    "smalldatetime": (datetime(1900, 1, 1), datetime(2079, 6, 6, 23, 59, 29)),
}
# Field type of the dataset version -> server types it may stand for.
_COMPATIBLE: Final[dict[str, frozenset[str]]] = {
    "integer": frozenset(_INTEGERS),
    "decimal": _DECIMALS,
    "string": _NATIONAL | _TEXT,
    "date": frozenset({"date"}),
    "timestamp": frozenset(_STAMPS),
    "boolean": frozenset({"bit"}),
}
_COMPARISONS: Final[dict[str, type[exp.Binary]]] = {
    "eq": exp.EQ,
    "ne": exp.NEQ,
    "lt": exp.LT,
    "le": exp.LTE,
    "gt": exp.GT,
    "ge": exp.GTE,
}
_AGGREGATES: Final[dict[str, Callable[[exp.Expr], exp.Expr]]] = {
    "count": lambda column: exp.Count(this=column),
    "count_distinct": lambda column: exp.Count(this=exp.Distinct(expressions=[column])),
    "sum": lambda column: exp.Sum(this=column),
    "avg": lambda column: exp.Avg(this=column),
    "min": lambda column: exp.Min(this=column),
    "max": lambda column: exp.Max(this=column),
}

type Scalar = str | int | float | bool | None
type Number = int | float | Decimal | None


@dataclass(frozen=True)
class AggregateRow:
    """One group: the value of each chosen dimension, and the metric's value."""

    dimensions: Mapping[str, Scalar]
    value: Number


@dataclass(frozen=True)
class SqlAggregate:
    """A metric as the person may see it, with what the provenance needs."""

    rows: tuple[AggregateRow, ...]
    statement: str
    catalog_id: str
    database: str
    object: str
    tool: str
    correlation_id: str


@dataclass(frozen=True)
class _Column:
    name: str
    base: str


class _Refused(Exception):  # noqa: N818 - internal signal, raised as a SourceError
    def __init__(self, error_class: ErrorClass, reason: str) -> None:
        super().__init__(reason)
        self.error_class = error_class
        self.reason = reason


def _invalid() -> _Refused:
    return _Refused(ErrorClass.INVALID_INPUT, "sql_selection_invalid")


def _shape() -> _Refused:
    return _Refused(ErrorClass.CONTRACT_MISMATCH, "sql_result_shape")


def _release(version: object) -> tuple[int, int, int] | None:
    """`major.minor.patch` of a release; a pre-release or another form is none."""
    match = _RELEASE.fullmatch(version) if isinstance(version, str) else None
    if match is None:
        return None
    return int(match[1]), int(match[2]), int(match[3])


# --- the selection of the person -------------------------------------------------


def _dimensions(value: object, allowed: Sequence[str]) -> list[str]:
    if not isinstance(value, list | tuple) or len(value) > MAX_DIMENSIONS:
        raise _invalid()
    if not all(isinstance(d, str) and d in allowed for d in value):
        raise _invalid()
    if len(set(value)) != len(value):
        raise _invalid()
    return list(value)


def _filter(value: object, fields: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != {"field", "op", "value"}:
        raise _invalid()
    name, op, given = value["field"], value["op"], value["value"]
    if not isinstance(name, str) or name not in fields:
        raise _invalid()
    if op not in (*_COMPARISONS, "in"):
        raise _invalid()
    if op == "in" and (not isinstance(given, list | tuple) or not 1 <= len(given) <= MAX_IN_VALUES):
        raise _invalid()
    return {"field": name, "op": op, "value": list(given) if op == "in" else given}


def _filters(value: object, fields: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(value, list | tuple) or len(value) > MAX_FILTERS:
        raise _invalid()
    return [_filter(item, fields) for item in value]


# --- literals of the column's own type -------------------------------------------


def _integer(value: object, base: str) -> exp.Expr:
    low, high = _INTEGERS[base]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _invalid()
    return exp.Literal.number(value)


def _decimal(value: object) -> exp.Expr:
    if isinstance(value, bool):
        raise _invalid()
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _invalid()
        text = format(Decimal(repr(value)), "f")
    elif isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value
    else:
        raise _invalid()
    # Digits only, no exponent: the column side is never converted.
    if not _NUMBER.fullmatch(text):
        raise _invalid()
    return exp.Literal.number(text)


def _text(value: object, base: str) -> exp.Expr:
    if not isinstance(value, str) or len(value) > MAX_TEXT or _HIDDEN.search(value):
        raise _invalid()
    return exp.National(this=value) if base in _NATIONAL else exp.Literal.string(value)


def _day(value: object) -> exp.Expr:
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise _invalid()
    try:
        date.fromisoformat(value)
    except ValueError:
        raise _invalid() from None
    return exp.Literal.string(value)


def _moment(value: object, base: str) -> exp.Expr:
    if isinstance(value, str) and _DAY.fullmatch(value):
        value = f"{value}T00:00:00"
    if not isinstance(value, str) or not _MOMENT.fullmatch(value):
        raise _invalid()
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise _invalid() from None
    low, high = _STAMPS[base]
    if not low <= moment <= high:
        raise _invalid()
    # `YYYY-MM-DDThh:mm:ss` reads the same under every DATEFORMAT setting.
    return exp.Literal.string(value)


def _bit(value: object) -> exp.Expr:
    if not isinstance(value, bool):
        raise _invalid()
    return exp.Literal.number(int(value))


def _literal(value: object, column: _Column) -> exp.Expr:
    base = column.base
    if base in _INTEGERS:
        return _integer(value, base)
    if base in _DECIMALS:
        return _decimal(value)
    if base in _NATIONAL | _TEXT:
        return _text(value, base)
    if base == "date":
        return _day(value)
    if base in _STAMPS:
        return _moment(value, base)
    return _bit(value)


# --- answers of the source ---------------------------------------------------------


def _columns(result: Mapping[str, Any] | None) -> dict[str, _Column]:
    """The readable columns from `sql_describe_object`, by their name in lower case."""
    listed = result.get("columns") if result is not None else None
    if not isinstance(listed, list) or len(listed) > MAX_COLUMNS:
        raise _Refused(ErrorClass.CONTRACT_MISMATCH, "sql_describe_shape")
    columns: dict[str, _Column] = {}
    for item in listed:
        name = item.get("name") if isinstance(item, dict) else None
        kind = item.get("type") if isinstance(item, dict) else None
        if not isinstance(name, str) or not isinstance(kind, str):
            raise _Refused(ErrorClass.CONTRACT_MISMATCH, "sql_describe_shape")
        match = _TYPE.fullmatch(kind.casefold())
        # Only names a field of a dataset version can stand for are kept.
        if _NAME.fullmatch(name) and match is not None:
            columns[name.casefold()] = _Column(name, match[1])
    return columns


def _scalar(value: object) -> Scalar:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, str) and len(value) <= MAX_TEXT * 20:
        return value
    raise _shape()


def _number(value: object) -> Number:
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, str) and _NUMBER.fullmatch(value):
        return Decimal(value)
    raise _shape()


def _rows(result: Mapping[str, Any] | None, dimensions: Sequence[str]) -> list[AggregateRow]:
    if result is None:
        raise _shape()
    columns, rows, truncated = result.get("columns"), result.get("rows"), result.get("truncated")
    expected = [f"d{i}" for i in range(len(dimensions))] + ["v"]
    if (
        not isinstance(columns, list)
        or [c.get("name") if isinstance(c, dict) else None for c in columns] != expected
        or not isinstance(rows, list)
        or not isinstance(truncated, bool)
    ):
        raise _shape()
    if truncated or len(rows) > ROW_LIMIT:
        # More groups than the row limit: no number at all (DAT-04-A4).
        raise _Refused(ErrorClass.INVALID_INPUT, "sql_result_incomplete")
    out = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(expected):
            raise _shape()
        values = {name: _scalar(value) for name, value in zip(dimensions, row, strict=False)}
        out.append(AggregateRow(values, _number(row[-1])))
    return out


# --- the adapter -------------------------------------------------------------------


def _guard_shape(
    dataset: Version, metric: Version, plan: _Plan, readable: Mapping[str, _Column]
) -> Shape:
    """What the query guard holds the statement against: names and types, never a text.

    Only the fields the person may read in a type they can stand for, with the
    source's spelling and type and the role the dataset version gives them.
    """
    columns = tuple(
        Column(readable[f["name"]].name, readable[f["name"]].base, f["role"])
        for f in dataset.content["selection"]["fields"]
        if f["name"] in readable and readable[f["name"]].base in _COMPATIBLE[f["type"]]
    )
    field = metric.content["field"]
    return Shape(
        database=plan.database,
        schema=plan.schema,
        table=plan.name,
        columns=columns,
        row_limit=ROW_LIMIT,
        measure=None if field is None else readable[field].name,
    )


@dataclass(frozen=True)
class _Plan:
    catalog_id: str
    database: str
    schema: str
    name: str
    dimensions: list[str]
    filters: list[dict[str, Any]]


class SqlSource:
    """Reads a metric of a dataset on the SQL source as the calling person (way a)."""

    def __init__(self, gateway: SourceGateway) -> None:
        self._gateway = gateway

    def aggregate(
        self,
        caller: Caller,
        dataset: Version,
        metric: Version,
        *,
        dimensions: object,
        filters: object,
    ) -> SqlAggregate:
        """The metric per chosen dimension; `SourceError` when there is no number to show."""
        cid = caller.correlation_id
        try:
            plan = self._plan(dataset, metric, dimensions, filters)
            self._strict_mode(plan.catalog_id, cid)
            readable = self._describe(caller, plan)
            statement = self._statement(dataset, metric, plan, readable)
            result = self._gateway.call(
                caller,
                plan.catalog_id,
                RUN_TOOL,
                {"database": plan.database, "sql": statement, "limit": ROW_LIMIT},
                shape=_guard_shape(dataset, metric, plan, readable),
            )
            rows = _rows(result.structured, plan.dimensions)
        except _Refused as refused:
            # The case behind the code, for the operator; no value, no statement.
            log.info("sql source refused: correlation_id=%s reason=%s", cid, refused.reason)
            raise SourceError(refused.error_class, refused.reason, cid) from None
        return SqlAggregate(
            rows=tuple(rows),
            statement=statement,
            catalog_id=plan.catalog_id,
            database=plan.database,
            object=f"{plan.schema}.{plan.name}",
            tool=RUN_TOOL,
            correlation_id=cid,
        )

    @staticmethod
    def _plan(dataset: Version, metric: Version, dimensions: object, filters: object) -> _Plan:
        if (
            dataset.kind != "dataset"
            or metric.kind != "metric"
            or metric.content["dataset"] != {"id": dataset.id, "version": dataset.version}
        ):
            raise _invalid()
        source = dataset.content["source"]
        if source["operation"] != RUN_TOOL:
            raise _Refused(ErrorClass.INVALID_INPUT, "sql_way_not_supported")
        parts = dataset.content["selection"]["object"].split(".")
        if (
            len(parts) != 3  # noqa: PLR2004 - database, schema and name
            or not _DATABASE.fullmatch(parts[0])
            or parts[1].casefold() in _SYSTEM_SCHEMAS
        ):
            raise _Refused(ErrorClass.INVALID_INPUT, "sql_object_invalid")
        fields = {f["name"]: f for f in dataset.content["selection"]["fields"]}
        return _Plan(
            catalog_id=source["catalog_id"],
            database=parts[0],
            schema=parts[1],
            name=parts[2],
            dimensions=_dimensions(dimensions, metric.content["dimensions_allowed"]),
            filters=_filters(filters, fields),
        )

    def _strict_mode(self, catalog_id: str, cid: str) -> None:
        entry = self._gateway.catalog.source(catalog_id, cid).entry
        release = _release(entry.version)
        if entry.provider != STRICT_PROVIDER or release is None or release < STRICT_SINCE:
            raise _Refused(ErrorClass.CONTRACT_MISMATCH, "sql_strict_mode_missing")

    def _describe(self, caller: Caller, plan: _Plan) -> dict[str, _Column]:
        result = self._gateway.call(
            caller,
            plan.catalog_id,
            DESCRIBE_TOOL,
            {"database": plan.database, "object": f"{plan.schema}.{plan.name}"},
        )
        return _columns(result.structured)

    @staticmethod
    def _statement(
        dataset: Version, metric: Version, plan: _Plan, readable: Mapping[str, _Column]
    ) -> str:
        fields = {f["name"]: f for f in dataset.content["selection"]["fields"]}

        def column(name: str) -> _Column:
            found = readable.get(name)
            if found is None:
                # Not readable for the person, or not there: one answer (DAT-12-A3/A4).
                raise _Refused(ErrorClass.FORBIDDEN_OR_NOT_FOUND, "sql_column_not_readable")
            if found.base not in _COMPATIBLE[fields[name]["type"]]:
                raise _Refused(ErrorClass.CONTRACT_MISMATCH, "sql_column_type_changed")
            return found

        def ref(name: str) -> exp.Column:
            return exp.column(column(name).name, quoted=True)

        conditions: list[exp.Expr] = []
        every = [
            *dataset.content["selection"]["fixed_filters"],
            *metric.content["fixed_filters"],
            *plan.filters,
        ]
        for item in every:
            target = column(item["field"])
            if item["op"] == "in":
                values = [_literal(v, target) for v in item["value"]]
                conditions.append(exp.In(this=ref(item["field"]), expressions=values))
            else:
                compare = _COMPARISONS[item["op"]]
                literal = _literal(item["value"], target)
                conditions.append(compare(this=ref(item["field"]), expression=literal))
        field = metric.content["field"]
        measure = exp.Star() if field is None else ref(field)
        value = _AGGREGATES[metric.content["aggregate"]](measure)
        query = exp.select(
            *(exp.alias_(ref(d), f"d{i}") for i, d in enumerate(plan.dimensions)),
            exp.alias_(value, "v"),
        ).from_(exp.table_(plan.name, db=plan.schema, quoted=True))
        if conditions:
            query = query.where(*conditions)
        if plan.dimensions:
            query = query.group_by(*(ref(d) for d in plan.dimensions))
            query = query.order_by(*(ref(d) for d in plan.dimensions))
        statement = query.limit(ROW_LIMIT + 1).sql(dialect="tsql")
        if len(statement) > MAX_STATEMENT:
            raise _invalid()
        return statement
