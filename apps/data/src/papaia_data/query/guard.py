"""The query guard: one reading statement, checked outside the model (d&a 1.6, F-D06; DAT-21).

Every statement Data sends to an SQL source is checked here once more, after
it was built and before it leaves: the text is parsed again in the T-SQL
dialect and every node of the syntax tree is held against a positive list for
one dataset version (`Shape`). Structured calls (way b, `sql_query_table`) are
checked field by field. The module imports nothing of Data, in particular not
the code that builds statements, so an error there is caught here
(DAT-21-A2, ADR 0025). The source checks once more after this.

Rules beyond the tree, from the SQL spike (d&a 1.6, "Pruefregeln"):

- comments are refused in the raw text, ODBC escapes (`{`, `}`), statement
  separators, variables and temporary objects outside literals;
- control and format characters are refused anywhere, any character outside
  ASCII outside literals and bracketed names;
- the text must be exactly the rendering of its own tree (canonical), and the
  literals a plain T-SQL reading finds must be the literals of the tree, so
  the checked text is the text the server reads;
- right-hand sides are typed literals only, of the declared column type
  (`DATA-SQL-TYPE`); no expression, no conversion, no `CASE`.

A refusal names a fixed rule word, never any part of the text. Model answers
and source contents never reach this module as anything but literal values.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

GUARD_CODE: Final = "DATA-SQL-GUARD"
TYPE_CODE: Final = "DATA-SQL-TYPE"
# An error answer of an SQL source; its text is never passed on (d&a 1.6).
ERROR_CODE: Final = "DATA-SQL-ERROR"

MAX_TEXT: Final = 8000
MAX_LITERAL: Final = 4000
MAX_IN_VALUES: Final = 100
MAX_PREDICATES: Final = 100
MAX_NESTING: Final = 4
MAX_ROW_LIMIT: Final = 100_000

type Role = Literal["dimension", "time", "measure"]
ROLES: Final = ("dimension", "time", "measure")

# Declared column types of the source (`sql_describe_object`) by literal family.
_TYPE_FAMILY: Final = {
    "nvarchar": "ntext",
    "nchar": "ntext",
    "varchar": "text",
    "char": "text",
    "tinyint": "integer",
    "smallint": "integer",
    "int": "integer",
    "bigint": "integer",
    "decimal": "exact",
    "numeric": "exact",
    "money": "exact",
    "smallmoney": "exact",
    "float": "approximate",
    "real": "approximate",
    "date": "date",
    "datetime": "datetime",
    "datetime2": "datetime",
    "smalldatetime": "datetime",
    "datetimeoffset": "datetime",
    "bit": "bit",
}
_INTEGER_RANGE: Final = {
    "tinyint": (0, 255),
    "smallint": (-(2**15), 2**15 - 1),
    "int": (-(2**31), 2**31 - 1),
    "bigint": (-(2**63), 2**63 - 1),
}
_TEXT_FAMILIES: Final = frozenset({"ntext", "text"})
_NUMBER_FAMILIES: Final = frozenset({"integer", "exact", "approximate"})

_NAME = re.compile(r"[^\W\d]\w{0,127}")
# A database is only compared with the call's argument, never part of the text.
_DATABASE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_ALIAS = re.compile(r"[a-z_][a-z0-9_]{0,30}")
_INTEGER = re.compile(r"[0-9]{1,19}")
_DECIMAL = re.compile(r"[0-9]{1,38}(?:\.[0-9]{1,38})?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DATETIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,7})?")
_SYSTEM_SCHEMAS: Final = frozenset({"sys", "information_schema"})
_QUARTER: Final = frozenset({"quarter", "qq", "q"})

# Every node type that may appear at all, with the arguments it may carry; a
# node of any other type, or with any other argument set, is refused.
_NODES: Final[dict[type, frozenset[str]]] = {
    exp.Select: frozenset({"expressions", "from_", "where", "group", "order", "limit"}),
    exp.From: frozenset({"this"}),
    exp.Table: frozenset({"this", "db"}),
    exp.Identifier: frozenset({"this", "quoted"}),
    exp.Column: frozenset({"this"}),
    exp.Alias: frozenset({"this", "alias"}),
    exp.Count: frozenset({"this"}),
    exp.Distinct: frozenset({"expressions"}),
    exp.Star: frozenset(),
    exp.Sum: frozenset({"this"}),
    exp.Avg: frozenset({"this"}),
    exp.Min: frozenset({"this"}),
    exp.Max: frozenset({"this"}),
    exp.Year: frozenset({"this"}),
    exp.Month: frozenset({"this"}),
    exp.TsOrDsToDate: frozenset({"this", "default_date"}),
    exp.Extract: frozenset({"this", "expression"}),
    exp.Var: frozenset({"this"}),
    exp.Where: frozenset({"this"}),
    exp.And: frozenset({"this", "expression"}),
    exp.Or: frozenset({"this", "expression"}),
    exp.Paren: frozenset({"this"}),
    exp.Not: frozenset({"this"}),
    exp.EQ: frozenset({"this", "expression"}),
    exp.NEQ: frozenset({"this", "expression"}),
    exp.LT: frozenset({"this", "expression"}),
    exp.LTE: frozenset({"this", "expression"}),
    exp.GT: frozenset({"this", "expression"}),
    exp.GTE: frozenset({"this", "expression"}),
    exp.In: frozenset({"this", "expressions"}),
    exp.Between: frozenset({"this", "low", "high"}),
    exp.Is: frozenset({"this", "expression"}),
    exp.Null: frozenset(),
    exp.Like: frozenset({"this", "expression"}),
    exp.Literal: frozenset({"this", "is_string"}),
    exp.National: frozenset({"this"}),
    exp.Neg: frozenset({"this"}),
    exp.Group: frozenset({"expressions"}),
    exp.Order: frozenset({"expressions"}),
    exp.Ordered: frozenset({"this", "desc", "nulls_first"}),
    exp.Limit: frozenset({"expression"}),
}
_COMPARISONS: Final = (exp.EQ, exp.NEQ, exp.LT, exp.LTE, exp.GT, exp.GTE)
_MEASURE_AGGREGATES: Final = (exp.Sum, exp.Avg, exp.Min, exp.Max)

# Operators of way b, as the SQL tool server names them.
_TABLE_OPERATORS: Final = frozenset(
    {"eq", "ne", "lt", "le", "gt", "ge", "like", "in", "between", "is_null"}
)
_RUN_KEYS: Final = frozenset({"database", "sql", "limit"})
_TABLE_KEYS: Final = frozenset({"database", "object", "columns", "filters", "order_by", "limit"})
_TABLE_REQUIRED: Final = frozenset({"database", "object", "columns", "limit"})


class QueryRefused(ValueError):  # noqa: N818 - answered as 422, named for the API
    """The guard refused a statement or a call; `rule` is a fixed word, `code` the module code."""

    def __init__(self, rule: str, code: str = GUARD_CODE) -> None:
        super().__init__(f"{code}: {rule}")
        self.rule = rule
        self.code = code


def _refuse(rule: str) -> QueryRefused:
    return QueryRefused(rule)


def _type_refusal() -> QueryRefused:
    return QueryRefused("literal_type", TYPE_CODE)


# --- the shape of one dataset version ----------------------------------------------


@dataclass(frozen=True)
class Column:
    """One column of the dataset version: its name in the source, declared type and role."""

    name: str
    sql_type: str
    role: Role

    @property
    def family(self) -> str:
        return _TYPE_FAMILY[self.sql_type]


@dataclass(frozen=True)
class Shape:
    """What a statement may touch: one object, its columns, the aggregate field, the row limit.

    The caller fills it from the dataset version and the source's description
    of the object; names and types only, never a title or a description.
    """

    database: str
    schema: str
    table: str
    columns: tuple[Column, ...]
    row_limit: int
    measure: str | None = None
    stand: str | None = None

    def __post_init__(self) -> None:
        database: object = self.database
        if not isinstance(database, str) or not _DATABASE.fullmatch(database):
            raise ValueError("shape: malformed database")
        for name in (self.schema, self.table):
            _shape_name(name)
        if self.schema.lower() in _SYSTEM_SCHEMAS:
            raise ValueError("shape: system schema")
        if not self.columns:
            raise ValueError("shape: no columns")
        names = [c.name for c in self.columns]
        if len(set(names)) != len(names):
            raise ValueError("shape: duplicate column")
        for column in self.columns:
            _shape_name(column.name)
            if column.sql_type not in _TYPE_FAMILY:
                raise ValueError("shape: column type not admitted")
            if column.role not in ROLES:
                raise ValueError("shape: column role not admitted")
        # Typed as int, but filled from plain values as well (`from_dict`).
        limit: object = self.row_limit
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_ROW_LIMIT:
            raise ValueError("shape: row limit")
        by_name = {c.name: c for c in self.columns}
        if self.measure is not None and self.measure not in by_name:
            raise ValueError("shape: measure is not a column")
        if self.stand is not None and (
            self.stand not in by_name or by_name[self.stand].family not in ("date", "datetime")
        ):
            raise ValueError("shape: stand is not a time column")

    @classmethod
    def from_dict(cls, raw: object) -> Shape:
        """A shape from plain values; unknown fields are refused, every value checked."""
        keys = {"database", "schema", "table", "columns", "row_limit", "measure", "stand"}
        if not isinstance(raw, Mapping) or set(raw) - keys:
            raise ValueError("shape: unknown field")
        body: Mapping[str, Any] = raw
        columns = body.get("columns")
        if not isinstance(columns, list):
            raise ValueError("shape: columns")
        parsed = []
        for item in columns:
            if not isinstance(item, Mapping) or set(item) != {"name", "sql_type", "role"}:
                raise ValueError("shape: column fields")
            parsed.append(Column(item["name"], item["sql_type"], item["role"]))
        # Types are checked in __post_init__, as for a shape built in code.
        return cls(
            database=body.get("database"),  # type: ignore[arg-type]
            schema=body.get("schema"),  # type: ignore[arg-type]
            table=body.get("table"),  # type: ignore[arg-type]
            columns=tuple(parsed),
            row_limit=body.get("row_limit"),  # type: ignore[arg-type]
            measure=body.get("measure"),
            stand=body.get("stand"),
        )

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)


def _shape_name(name: object) -> None:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("shape: malformed name")


# --- way a: the finished statement --------------------------------------------------


def check_statement(text: object, shape: Shape) -> str:
    """Return `text` unchanged when it is one reading statement of the shape; else refuse."""
    if not isinstance(text, str):
        raise _refuse("not_text")
    if not text or len(text) > MAX_TEXT:
        raise _refuse("length")
    _check_characters(text)
    literals = _plain_literals(text)
    tree = _parse(text)
    _check_nodes(tree)
    if tree.sql(dialect="tsql") != text:
        # Only the canonical rendering of its own tree is accepted, so no
        # spacing, case or spelling can mean something else to the server.
        raise _refuse("not_canonical")
    if sorted(_tree_literals(tree)) != sorted(literals):
        raise _refuse("literal_mismatch")
    _Statement(tree, shape).check()
    return text


def _tree_literals(tree: exp.Expression) -> list[str]:
    """The string literals of the tree, without the default date the parser adds to YEAR/MONTH."""
    return [
        node.this
        for node in tree.walk()
        if isinstance(node, exp.National)
        or (
            isinstance(node, exp.Literal)
            and node.is_string
            and not (isinstance(node.parent, exp.TsOrDsToDate) and node.arg_key == "default_date")
        )
    ]


def _check_characters(text: str) -> None:
    for char in text:
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            raise _refuse("control_character")
    if "--" in text or "/*" in text or "*/" in text:
        # In the raw text, also inside literals: no reading of the text can
        # turn a part of it into a comment.
        raise _refuse("comment")


def _plain_literals(text: str) -> list[str]:
    """The string literals of `text` read by plain T-SQL rules; checks what lies outside them.

    T-SQL knows no backslash escape: a quote ends a literal unless it is doubled.
    Bracketed and double-quoted names are skipped the same way.
    """
    found: list[str] = []
    i, size = 0, len(text)
    while i < size:
        char = text[i]
        if char in "'[\"":
            close = "]" if char == "[" else char
            j, part = i + 1, []
            while True:
                if j >= size:
                    raise _refuse("unterminated")
                if text[j] == close:
                    if j + 1 < size and text[j + 1] == close:
                        part.append(close)
                        j += 2
                        continue
                    break
                part.append(text[j])
                j += 1
            value = "".join(part)
            if char == "'":
                if len(value) > MAX_LITERAL:
                    raise _refuse("length")
                found.append(value)
            i = j + 1
            continue
        _check_outside(char)
        i += 1
    return found


def _check_outside(char: str) -> None:
    if char in "{}":
        raise _refuse("odbc_escape")
    if char == ";":
        raise _refuse("statement_separator")
    if char == "@":
        raise _refuse("variable")
    if char == "#":
        raise _refuse("temporary_object")
    if not char.isascii():
        raise _refuse("not_ascii")


def _parse(text: str) -> exp.Expression:
    try:
        statements = [s for s in sqlglot.parse(text, dialect="tsql") if s is not None]
    except (SqlglotError, RecursionError, ValueError):
        raise _refuse("unparseable") from None
    if len(statements) != 1:
        raise _refuse("statement_count")
    (tree,) = statements
    if type(tree) is not exp.Select:
        raise _refuse("statement_type")
    return tree


def _check_nodes(tree: exp.Expression) -> None:
    """The positive list over every node of the tree, its type and its arguments."""
    for node in tree.walk():
        if node.comments:
            raise _refuse("comment")
        allowed = _NODES.get(type(node))
        if allowed is None:
            raise _refuse("subquery" if isinstance(node, exp.Subquery) else "node_type")
        if type(node) is exp.Select and node is not tree:
            raise _refuse("subquery")
        for key, value in node.args.items():
            if key not in allowed and value not in (None, False, [], ""):
                raise _refuse(_ARGUMENT_RULES.get(key, "node_argument"))


_ARGUMENT_RULES: Final = {
    "joins": "join",
    "laterals": "join",
    "with_": "cte",
    "with": "cte",
    "query": "subquery",
    "into": "write",
    "hints": "table_hint",
    "sample": "tablesample",
    "alias": "alias",
    "table": "column_qualifier",
}


class _Statement:
    """Structural checks of one parsed SELECT against the shape."""

    def __init__(self, tree: exp.Expression, shape: Shape) -> None:
        self.tree = tree
        self.shape = shape
        self.aliases: set[str] = set()
        self.plain: list[exp.Expression] = []
        self.predicates = 0

    def check(self) -> None:
        tree = self.tree
        self._top(tree.args.get("limit"))
        self._from(tree.args.get("from_"))
        where = tree.args.get("where")
        if where is not None:
            self._condition(where.this, None, 0)
        aggregates = 0
        for item in tree.expressions:
            aggregates += self._item(item)
        if not aggregates:
            # Way a answers aggregates only; rows of a source never leave it here.
            raise _refuse("no_aggregate")
        self._group(tree.args.get("group"))
        self._order(tree.args.get("order"))

    # SELECT list ---------------------------------------------------------------

    def _item(self, item: exp.Expression) -> int:
        value = item
        if isinstance(item, exp.Alias):
            name = item.args["alias"]
            if not (
                isinstance(name, exp.Identifier)
                and not name.quoted
                and _ALIAS.fullmatch(name.this)
                and name.this not in self.aliases
            ):
                raise _refuse("alias")
            self.aliases.add(name.this)
            value = item.this
        if isinstance(value, exp.Count | exp.Sum | exp.Avg | exp.Min | exp.Max):
            self._aggregate(value)
            return 1
        self._grouping(value)
        self.plain.append(value)
        return 0

    def _aggregate(self, node: exp.Expression) -> None:
        if isinstance(node, exp.Count):
            argument = node.this
            if isinstance(argument, exp.Star):
                return
            if isinstance(argument, exp.Distinct) and len(argument.expressions) == 1:
                argument = argument.expressions[0]
            if isinstance(argument, exp.Column):
                # COUNT of one column of the dataset, also DISTINCT: the
                # metric's `count` and `count_distinct` over a field.
                self._column(argument)
                return
            raise _refuse("count_shape")
        column = self._column(node.this)
        ordered = _NUMBER_FAMILIES | {"date", "datetime"}
        admitted = _NUMBER_FAMILIES if isinstance(node, exp.Sum | exp.Avg) else ordered
        if column.name == self.shape.measure and column.family in admitted:
            return
        if isinstance(node, exp.Max) and column.name == self.shape.stand:
            return
        raise _refuse("aggregate_column")

    def _grouping(self, node: exp.Expression) -> Column:
        """A dimension, or YEAR, MONTH or DATEPART(quarter, ...) of a time column."""
        if isinstance(node, exp.Column):
            column = self._column(node)
            if column.role not in ("dimension", "time"):
                raise _refuse("not_a_dimension")
            return column
        if isinstance(node, exp.Year | exp.Month):
            inner = node.this
            if isinstance(inner, exp.TsOrDsToDate):
                inner = inner.this
            return self._time(inner)
        if isinstance(node, exp.Extract):
            part = node.this
            if not (isinstance(part, exp.Var) and str(part.this).lower() in _QUARTER):
                raise _refuse("time_function")
            return self._time(node.expression)
        raise _refuse("select_item")

    def _time(self, node: exp.Expression) -> Column:
        column = self._column(node)
        if column.role != "time" or column.family not in ("date", "datetime"):
            raise _refuse("time_function")
        return column

    def _column(self, node: object) -> Column:
        if not isinstance(node, exp.Column) or not isinstance(node.this, exp.Identifier):
            raise _refuse("column")
        column = self.shape.column(node.this.this)
        if column is None:
            raise _refuse("column")
        return column

    # FROM and TOP --------------------------------------------------------------

    def _top(self, limit: object) -> None:
        if not isinstance(limit, exp.Limit):
            raise _refuse("top_missing")
        value = limit.expression
        if not (
            type(value) is exp.Literal and not value.is_string and _INTEGER.fullmatch(value.this)
        ):
            raise _refuse("top_missing")
        if not 1 <= int(value.this) <= self.shape.row_limit + 1:
            raise _refuse("top_too_large")

    def _from(self, source: object) -> None:
        if not isinstance(source, exp.From):
            raise _refuse("object")
        table = source.this
        if not isinstance(table, exp.Table):
            raise _refuse("object")
        name, schema = table.args.get("this"), table.args.get("db")
        if not (isinstance(name, exp.Identifier) and isinstance(schema, exp.Identifier)):
            raise _refuse("object")
        if (schema.this, name.this) != (self.shape.schema, self.shape.table):
            raise _refuse("object")

    # WHERE ---------------------------------------------------------------------

    def _condition(self, node: exp.Expression, outer: type | None, depth: int) -> None:
        while isinstance(node, exp.Paren):
            node = node.this
        if isinstance(node, exp.And | exp.Or):
            kind = type(node)
            if kind is not outer:
                depth += 1
                if depth > MAX_NESTING:
                    raise _refuse("nesting")
            self._condition(node.this, kind, depth)
            self._condition(node.expression, kind, depth)
            return
        self.predicates += 1
        if self.predicates > MAX_PREDICATES:
            raise _refuse("predicates")
        self._predicate(node)

    def _predicate(self, node: exp.Expression) -> None:
        if isinstance(node, exp.Not):
            if not isinstance(node.this, exp.Is):
                raise _refuse("predicate_shape")
            node = node.this
        if isinstance(node, exp.Is):
            self._subject(node.this)
            if not isinstance(node.expression, exp.Null):
                raise _refuse("predicate_shape")
            return
        if isinstance(node, exp.In):
            column = self._subject(node.this)
            values = node.expressions
            if not 1 <= len(values) <= MAX_IN_VALUES:
                raise _refuse("in_values")
            for value in values:
                _literal(value, column)
            return
        if isinstance(node, exp.Between):
            column = self._subject(node.this)
            _literal(node.args["low"], column)
            _literal(node.args["high"], column)
            return
        if isinstance(node, exp.Like):
            column = self._subject(node.this)
            if column.role != "dimension" or column.family not in _TEXT_FAMILIES:
                raise _refuse("like_on_non_text")
            _literal(node.expression, column)
            return
        if isinstance(node, _COMPARISONS):
            column = self._subject(node.this)
            _literal(node.expression, column)
            return
        raise _refuse("predicate_shape")

    def _subject(self, node: object) -> Column:
        if not isinstance(node, exp.Column):
            raise _refuse("predicate_shape")
        return self._column(node)

    # GROUP BY and ORDER BY -----------------------------------------------------

    def _group(self, group: object) -> None:
        keys = [] if group is None else list(group.expressions)  # type: ignore[attr-defined]
        if len(keys) != len(self.plain) or any(
            sum(key == item for key in keys) != 1 for item in self.plain
        ):
            # Exactly the chosen dimensions, each once.
            raise _refuse("group_by")

    def _order(self, order: object) -> None:
        if order is None:
            return
        for ordered in order.expressions:  # type: ignore[attr-defined]
            target = ordered.this
            if isinstance(target, exp.Column) and isinstance(target.this, exp.Identifier):
                name = target.this
                if not name.quoted and name.this in self.aliases:
                    continue
            if any(target == item for item in self.plain):
                continue
            raise _refuse("order_by")


def _literal(node: object, column: Column) -> None:
    """A typed literal of exactly the column's type (RE-60); anything else is refused."""
    negative = False
    if isinstance(node, exp.Neg):
        negative, node = True, node.this
    if type(node) is exp.National:
        family, value, string = "ntext", node.this, True
    elif type(node) is exp.Literal:
        family, value, string = "", node.this, bool(node.is_string)
    else:
        raise _refuse("predicate_shape")
    if not isinstance(value, str):
        raise _refuse("predicate_shape")
    target = column.family
    if family == "ntext" or target == "ntext":
        if family != "ntext" or target != "ntext" or negative:
            raise _type_refusal()
        return
    if string:
        _string_literal(value, column, negative=negative)
    else:
        _number_literal(value, column, negative=negative)


def _string_literal(value: str, column: Column, *, negative: bool) -> None:
    target = column.family
    if negative:
        raise _type_refusal()
    if target == "text":
        return
    if target == "date" and _iso(value, _DATE, date.fromisoformat):
        return
    if target == "datetime" and _iso(value, _DATETIME, _timestamp):
        return
    raise _type_refusal()


def _number_literal(value: str, column: Column, *, negative: bool) -> None:
    target = column.family
    if target == "bit":
        if negative or value not in ("0", "1"):
            raise _type_refusal()
        return
    if target == "integer":
        if not _INTEGER.fullmatch(value):
            raise _type_refusal()
        low, high = _INTEGER_RANGE[column.sql_type]
        number = -int(value) if negative else int(value)
        if not low <= number <= high:
            raise _type_refusal()
        return
    if target in ("exact", "approximate") and _DECIMAL.fullmatch(value):
        return
    raise _type_refusal()


def _timestamp(value: str) -> datetime:
    # Seven fractional digits are valid in the source; the check needs six.
    head, _, fraction = value.partition(".")
    return datetime.fromisoformat(f"{head}.{fraction[:6]}" if fraction else head)


def _iso(value: str, pattern: re.Pattern[str], parse: Callable[[str], object]) -> bool:
    if not pattern.fullmatch(value):
        return False
    try:
        parse(value)
    except ValueError:
        return False
    return True


def check_run_arguments(arguments: object, shape: Shape) -> dict[str, Any]:
    """The arguments of `sql_run_select`: the shape's database, a checked statement, a limit."""
    body = _arguments(arguments, _RUN_KEYS, _RUN_KEYS)
    _database(body["database"], shape)
    check_statement(body["sql"], shape)
    _limit(body["limit"], shape)
    return body


# --- way b: structured arguments --------------------------------------------------------


def check_table_arguments(arguments: object, shape: Shape) -> dict[str, Any]:
    """The arguments of `sql_query_table` against the shape; returned unchanged."""
    body = _arguments(arguments, _TABLE_KEYS, _TABLE_REQUIRED)
    _database(body["database"], shape)
    if body["object"] != f"{shape.schema}.{shape.table}":
        raise _refuse("object")
    columns = body["columns"]
    if not isinstance(columns, list) or not 1 <= len(columns) <= len(shape.columns):
        raise _refuse("columns")
    if len(set(map(repr, columns))) != len(columns):
        raise _refuse("columns")
    for name in columns:
        if not isinstance(name, str) or shape.column(name) is None:
            raise _refuse("column")
    filters = body.get("filters", [])
    if not isinstance(filters, list) or len(filters) > MAX_PREDICATES:
        raise _refuse("predicates")
    for item in filters:
        _table_filter(item, shape)
    order = body.get("order_by", [])
    if not isinstance(order, list) or len(order) > len(columns):
        raise _refuse("order_by")
    for item in order:
        if (
            not isinstance(item, dict)
            or set(item) != {"column", "direction"}
            or item["column"] not in columns
            or item["direction"] not in ("asc", "desc")
        ):
            raise _refuse("order_by")
    _limit(body["limit"], shape)
    return body


def _arguments(arguments: object, keys: frozenset[str], required: frozenset[str]) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise _refuse("arguments")
    if set(arguments) - keys:
        raise _refuse("unknown_field")
    if required - set(arguments):
        raise _refuse("required")
    return arguments


def _database(value: object, shape: Shape) -> None:
    if value != shape.database:
        raise _refuse("database")


def _limit(value: object, shape: Shape) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= shape.row_limit:
        raise _refuse("top_missing")


def _table_filter(item: object, shape: Shape) -> None:
    if not isinstance(item, dict) or set(item) != {"column", "op", "value"}:
        raise _refuse("filter_fields")
    name, op, value = item["column"], item["op"], item["value"]
    column = shape.column(name) if isinstance(name, str) else None
    if column is None:
        raise _refuse("column")
    if op not in _TABLE_OPERATORS:
        raise _refuse("operator")
    if op == "is_null":
        if not isinstance(value, bool):
            raise _refuse("predicate_shape")
        return
    if op == "like" and (column.role != "dimension" or column.family not in _TEXT_FAMILIES):
        raise _refuse("like_on_non_text")
    if op == "in":
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_IN_VALUES:
            raise _refuse("in_values")
        values: Sequence[object] = value
    elif op == "between":
        if not isinstance(value, list) or len(value) != 2:  # noqa: PLR2004 - low and high
            raise _refuse("predicate_shape")
        values = value
    else:
        values = [value]
    for single in values:
        _table_value(single, column)


def _table_value(value: object, column: Column) -> None:
    """A parameter value of the column's own type."""
    family = column.family
    if family in _TEXT_FAMILIES:
        _text_value(value)
    elif family == "bit":
        if not isinstance(value, bool):
            raise _type_refusal()
    elif isinstance(value, bool):
        raise _type_refusal()
    elif family == "integer":
        low, high = _INTEGER_RANGE[column.sql_type]
        if not isinstance(value, int) or not low <= value <= high:
            raise _type_refusal()
    elif family in ("exact", "approximate"):
        if not (isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))):
            raise _type_refusal()
    elif not (
        isinstance(value, str)
        and (
            (family == "date" and _iso(value, _DATE, date.fromisoformat))
            or (family == "datetime" and _iso(value, _DATETIME, _timestamp))
        )
    ):
        raise _type_refusal()


def _text_value(value: object) -> None:
    if not isinstance(value, str):
        raise _type_refusal()
    if len(value) > MAX_LITERAL:
        raise _refuse("length")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn") for c in value):
        raise _refuse("control_character")
