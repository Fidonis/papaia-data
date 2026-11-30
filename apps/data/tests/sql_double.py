"""A SQL tool server double: `sql_describe_object` and `sql_run_select` as the
SQL source answers them, over synthetic sales orders with row and column rights.

The double evaluates the statement it receives with the syntax tree of the
T-SQL dialect against the rows the calling person may see, so a test can
compare a number from Data with the direct query over the same rows. Rights
follow d&a 1.18: Anna sees every region, Ben all but Nord and not the column
`Marge`; nobody in the tests may read `personal.Gehaelter`. The canary order
K-SQL (customer `KANARIE-SQL-7F3A`) lies in Nord and is visible to Anna only.

Refusals are JSON-RPC errors with the kit's `error.v1` envelope in
`error.data` and the server's own text in `error.message`, as the server
answers them; a test checks that the server's text never reaches a person.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import sqlglot
from papaia_kit.authz import Principal
from papaia_kit.errors import build_envelope
from sqlglot import exp
from sqlglot.executor import execute

DATABASE = "erp"
ORDERS = "vertrieb.Auftraege"
SALARIES = "personal.Gehaelter"
REGIONS = ("Nord", "Süd", "West", "Ost")
CANARY_CUSTOMER = 7373
CANARY_NAME = "KANARIE-SQL-7F3A"
CANARY_VALUE = Decimal("7373.00")
# Text of the server that must never reach a person.
SERVER_TEXT = "CROSS APPLY sys.objects refused near KANARIE-SQL-7F3A"

COLUMNS: tuple[tuple[str, str], ...] = (
    ("AuftragId", "int"),
    ("KundeId", "int"),
    ("Datum", "date"),
    ("Region", "nvarchar(20)"),
    ("Kanal", "varchar(10)"),
    ("Nettowert", "decimal(12,2)"),
    ("Marge", "decimal(12,2)"),
    ("GeaendertAm", "datetime2"),
    ("Storniert", "bit"),
)
_KIT_CODES = {
    "not_found_or_forbidden": "PK-ACCESS-001",
    "free_sql_blocked": "PK-ACCESS-001",
    "statement_not_allowed": "PK-INPUT-001",
    "rate_limited": "PK-RATE-001",
}


def orders() -> list[dict[str, Any]]:
    """400 synthetic orders over 2025 with a fixed seed, plus the canary order."""
    rng = random.Random(20261123)  # noqa: S311 - synthetic test data
    rows = []
    for number in range(1, 401):
        rows.append(
            {
                "AuftragId": number,
                "KundeId": rng.randint(1, 120),
                "Datum": f"2025-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
                "Region": rng.choice(REGIONS),
                "Kanal": rng.choice(("web", "shop")),
                "Nettowert": Decimal(rng.randint(1000, 500000)) / 100,
                "Marge": Decimal(rng.randint(100, 9000)) / 100,
                "GeaendertAm": f"2025-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}T10:00:00",
                "Storniert": rng.choice((0, 1)),
            }
        )
    rows.append(
        {
            "AuftragId": 9999,
            "KundeId": CANARY_CUSTOMER,
            "Datum": "2025-07-01",
            "Region": "Nord",
            "Kanal": "web",
            "Nettowert": CANARY_VALUE,
            "Marge": Decimal("1.00"),
            "GeaendertAm": "2025-07-01T09:30:00",
            "Storniert": 0,
        }
    )
    return rows


@dataclass
class Rights:
    regions: frozenset[str]
    hidden_columns: frozenset[str] = frozenset()


def _error(code: str, correlation_id: str | None) -> dict[str, Any]:
    envelope = build_envelope(
        _KIT_CODES[code], correlation_id=correlation_id, contract_code=code, retry_after=None
    )
    message = json.dumps({"error": code, "message": SERVER_TEXT, "hint": SERVER_TEXT})
    return {"error": {"code": -32000, "message": message, "data": envelope.to_dict()}}


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    return value


@dataclass
class ErpDouble:
    """The two tools of the SQL source over `orders()`; `rights` per subject."""

    rights: dict[str, Rights]
    rows: list[dict[str, Any]] = field(default_factory=orders)
    # A server code to refuse every `sql_run_select` with, e.g. `statement_not_allowed`.
    refuse: str | None = None
    # Replaces the answer of `sql_run_select` (shape tests).
    answer: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    column_types: dict[str, str] = field(default_factory=lambda: dict(COLUMNS))
    # Replaces the answer of `sql_describe_object` (shape tests).
    description: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    describes: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    statements: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def tools(self) -> dict[str, Callable[[Principal, dict[str, Any]], dict[str, Any]]]:
        return {"sql_describe_object": self.describe, "sql_run_select": self.run_select}

    def visible(self, sub: str) -> list[dict[str, Any]]:
        """The rows `sub` may see: the direct query of the tests runs over these."""
        rights = self.rights.get(sub)
        if rights is None:
            return []
        return [row for row in self.rows if row["Region"] in rights.regions]

    def _readable(self, sub: str) -> list[tuple[str, str]]:
        rights = self.rights[sub]
        return [(n, t) for n, t in self.column_types.items() if n not in rights.hidden_columns]

    def describe(self, principal: Principal, arguments: dict[str, Any]) -> dict[str, Any]:
        self.describes.append((principal.sub, arguments))
        if (
            principal.sub not in self.rights
            or arguments.get("database") != DATABASE
            or str(arguments.get("object", "")).casefold() != ORDERS.casefold()
        ):
            return _error("not_found_or_forbidden", principal.correlation_id)
        if self.description is not None:
            return _result(self.description(arguments))
        columns = [
            {"name": name, "type": kind, "nullable": False}
            for name, kind in self._readable(principal.sub)
        ]
        body = {
            "object": ORDERS,
            "kind": "table",
            "description": None,
            "columns": columns,
            "primary_key": ["AuftragId"],
            "foreign_keys": [],
            "row_filter": False,
        }
        return _result(body)

    def run_select(self, principal: Principal, arguments: dict[str, Any]) -> dict[str, Any]:
        self.statements.append((principal.sub, arguments))
        if self.refuse is not None:
            return _error(self.refuse, principal.correlation_id)
        if self.answer is not None:
            return _result(self.answer(arguments))
        statements = sqlglot.parse(arguments["sql"], read="tsql")
        if len(statements) != 1 or not isinstance(statements[0], exp.Select):
            return _error("statement_not_allowed", principal.correlation_id)
        tree = statements[0]
        tables = {f"{t.db}.{t.name}".casefold() for t in tree.find_all(exp.Table)}
        readable = {name.casefold() for name, _ in self._readable(principal.sub)}
        used = {c.name.casefold() for c in tree.find_all(exp.Column)}
        if tables != {ORDERS.casefold()} or not used <= readable | {"d0", "d1", "d2", "v"}:
            return _error("not_found_or_forbidden", principal.correlation_id)
        # The executor reads no N'..' literal; its value is the same text.
        tree = tree.transform(
            lambda node: exp.Literal.string(node.this) if isinstance(node, exp.National) else node
        )
        table = execute(
            tree, dialect="tsql", tables={"vertrieb": {"Auftraege": self.visible(principal.sub)}}
        )
        limit = arguments.get("limit") or 1000
        rows = [[_plain(value) for value in row] for row in table.rows]
        return _result(
            {
                "columns": [{"name": name, "type": "sql_variant"} for name in table.columns],
                "rows": rows[:limit],
                "row_count": min(len(rows), limit),
                "truncated": len(rows) > limit,
                "next_cursor": None,
            }
        )


def _result(body: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "result": {
            "content": [{"type": "text", "text": json.dumps(body)}],
            "structuredContent": dict(body),
            "isError": False,
        }
    }
