"""Synthetic datasets and metrics of the test stack, seeded over the API (F-D18, OPS-24).

One dataset over the synthetic table `vertrieb.Auftraege` of the SQL Server seed
(`scripts/demo_data.py`) and two metrics on it, so that Data's part of the
inventory holds two metrics in the reference system. Every value is invented.

The seeder writes through the REST routes with the token of a person who holds
`data-author`: the rights check and the audit rows of the service apply as to
anyone else. It is idempotent: an object that already holds the wanted content
is left alone (no write, no audit row); a changed one gets a new version on top
of its latest, never an overwrite.

Usage (the token is read from the environment, never from the command line):

    DATA_SEED_TOKEN=... python -m papaia_data.demo --url https://data.example \\
        --content-hash sha256:<content hash of the catalog entry>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

from papaia_data.definitions.model import Content

__all__ = ["METRICS", "Api", "Seeded", "SeedError", "dataset", "main", "seed"]

DATASET_ID: Final = "auftraege"
TOKEN_VARIABLE: Final = "DATA_SEED_TOKEN"  # noqa: S105 - the name of the variable
_HASH = re.compile(r"sha256:[0-9a-f]{64}")
_CODE = re.compile(r"PK-[A-Z]+-[0-9]{3}")
_TIMEOUT = 30.0


def dataset(content_hash: str) -> Content:
    """The demo dataset in the form the store keeps; `content_hash` is the catalog entry's."""
    return {
        "title": "Aufträge",
        "description": "Erfundene Aufträge des Teststapels über 24 Monate",
        "synonyms": ["Auftragseingang"],
        "source": {
            "catalog_id": "mcp-mssql",
            "operation": "sql_run_select",
            "content_hash": content_hash,
        },
        "selection": {
            "object": "vertrieb.Auftraege",
            "fields": [
                {
                    "name": "nettowert",
                    "meaning": "Auftragswert netto",
                    "unit": "EUR",
                    "type": "decimal",
                    "role": "measure",
                },
                {
                    "name": "region",
                    "meaning": "Vertriebsregion",
                    "unit": None,
                    "type": "string",
                    "role": "dimension",
                },
                {
                    "name": "datum",
                    "meaning": "Auftragsdatum",
                    "unit": None,
                    "type": "date",
                    "role": "time",
                },
                {
                    "name": "kunde_id",
                    "meaning": "Kundennummer",
                    "unit": None,
                    "type": "integer",
                    "role": "dimension",
                },
            ],
            "fixed_filters": [],
        },
        "data_class": "confidential",
    }


_REF: Final = {"id": DATASET_ID, "version": 1}
METRICS: Final[tuple[tuple[str, Content], ...]] = (
    (
        "auftragswert",
        {
            "title": "Auftragswert",
            "description": "Summe der Nettowerte aller Aufträge",
            "synonyms": ["Umsatz im Auftragseingang"],
            "dataset": _REF,
            "aggregate": "sum",
            "field": "nettowert",
            "fixed_filters": [{"field": "nettowert", "op": "gt", "value": 0}],
            "dimensions_allowed": ["region", "datum"],
            "data_class": "confidential",
        },
    ),
    (
        "auftragsanzahl",
        {
            "title": "Anzahl Aufträge",
            "description": "Zahl der Aufträge",
            "synonyms": [],
            "dataset": _REF,
            "aggregate": "count",
            "field": None,
            "fixed_filters": [],
            "dimensions_allowed": ["region", "datum"],
            "data_class": "confidential",
        },
    ),
)


class Api(Protocol):
    """One call to the service: method, path and JSON body; answers status and JSON."""

    def call(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> tuple[int, Any]: ...


class SeedError(RuntimeError):
    """A call was refused; the message names kind, id, status and error code, no content."""


@dataclass(frozen=True)
class Seeded:
    kind: str
    id: str
    version: int
    outcome: str  # created, unchanged, updated


def _refused(kind: str, object_id: str, status: int, answer: Any) -> SeedError:
    code = answer.get("code") if isinstance(answer, Mapping) else None
    shown = code if isinstance(code, str) and _CODE.fullmatch(code) else "-"
    return SeedError(f"{kind} {object_id}: {status} {shown}")


def _ensure(api: Api, kind: str, plural: str, object_id: str, content: Content) -> Seeded:
    status, found = api.call("GET", f"/api/v1/{plural}/{object_id}")
    if status == 404:  # noqa: PLR2004
        status, made = api.call("POST", f"/api/v1/{plural}", {"id": object_id, **content})
        if status != 201:  # noqa: PLR2004
            raise _refused(kind, object_id, status, made)
        return Seeded(kind, object_id, made["version"], "created")
    if status != 200:  # noqa: PLR2004
        raise _refused(kind, object_id, status, found)
    latest = found["versions"][-1]
    if all(latest.get(key) == value for key, value in content.items()):
        return Seeded(kind, object_id, latest["version"], "unchanged")
    body = {"base_version": found["latest_version"], **content}
    status, made = api.call("POST", f"/api/v1/{plural}/{object_id}/versions", body)
    if status not in (200, 201):
        raise _refused(kind, object_id, status, made)
    return Seeded(kind, object_id, made["version"], "updated" if status == 201 else "unchanged")  # noqa: PLR2004


def seed(api: Api, content_hash: str) -> list[Seeded]:
    """Bring the demo objects to their defined content; metrics on the dataset's latest version."""
    if not _HASH.fullmatch(content_hash):
        raise ValueError("content hash must be sha256:<64 hex>")
    report = [_ensure(api, "dataset", "datasets", DATASET_ID, dataset(content_hash))]
    ref = {"id": DATASET_ID, "version": report[0].version}
    for metric_id, content in METRICS:
        report.append(_ensure(api, "metric", "metrics", metric_id, {**content, "dataset": ref}))
    return report


class HttpApi:
    """The service over HTTPS with one bearer token; the token is never shown."""

    def __init__(self, base_url: str, token: str) -> None:
        self._base = base_url.rstrip("/")
        self._token = token

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(  # noqa: S310 - https only, checked in main
            self._base + path, data=data, method=method
        )
        request.add_header("Authorization", f"Bearer {self._token}")
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT) as answer:  # noqa: S310
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.loads(error.read())
            except ValueError:
                return error.code, None


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    import os  # noqa: PLC0415 - only the command reads the environment

    env = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(prog="python -m papaia_data.demo")
    parser.add_argument("--url", required=True, help="public https address of Data")
    parser.add_argument("--content-hash", required=True, help="content hash of the catalog entry")
    args = parser.parse_args(argv)
    url = urlsplit(args.url)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        print("seed: --url must be an https address without user information", file=sys.stderr)
        return 2
    if not _HASH.fullmatch(args.content_hash):
        print("seed: --content-hash must be sha256:<64 hex>", file=sys.stderr)
        return 2
    token = env.get(TOKEN_VARIABLE, "")
    if not token:
        print(f"seed: {TOKEN_VARIABLE} is not set", file=sys.stderr)
        return 2
    try:
        report = seed(HttpApi(args.url, token), args.content_hash)
    except (SeedError, OSError) as exc:
        print(f"seed: {exc}", file=sys.stderr)
        return 1
    for item in report:
        print(f"{item.kind} {item.id}@{item.version}: {item.outcome}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
