"""An archive tool server's answers and the analyses of the proof report tests (d&a 1.13).

`ArchiveDouble` answers as `paperless-mcp-rbac` does for an archive without
default shares (Ä-11): a document is visible to its owner only, unless it has
no owner (the shared demo documents). `upload_document` makes the uploading
person the owner and sets no share; a person in `no_write` may read but not
add documents.
"""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass, field
from typing import Any

from definitions_double import MemoryStore
from source_double import operation

from papaia_data.definitions.model import Ref
from papaia_data.definitions.store import NewVersion

DORA = "d0aa1b2c-3d4e-4f50-8a61-72b3c4d5e6f7"
TASK = "0f1e2d3c-4b5a-4968-8776-655443322110"

TYPES = {1: "Rechnung", 2: "Angebot", 3: "Vertrag"}
PAGING_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": ["string", "null"], "maxLength": 200},
        "page": {"type": "integer", "minimum": 1},
        "page_size": {"type": "integer", "minimum": 1},
        "ordering": {"type": ["string", "null"]},
    },
    "additionalProperties": False,
}
NO_ARGUMENTS = {"type": "object", "additionalProperties": False}
UPLOAD_SCHEMA = {
    "type": "object",
    "properties": {
        "file_base64": {"type": "string"},
        "filename": {"type": "string"},
        "title": {"type": ["string", "null"]},
        "correspondent": {"type": ["integer", "null"]},
        "document_type": {"type": ["integer", "null"]},
        "tags": {"type": ["array", "null"], "items": {"type": "integer"}},
        "created": {"type": ["string", "null"]},
    },
    "required": ["file_base64", "filename"],
    "additionalProperties": False,
}

DATASET: dict[str, Any] = {
    "title": "Belege im Archiv",
    "source": {
        "catalog_id": "paperless",
        "operation": "search_documents",
        "content_hash": "sha256:" + "b" * 64,
    },
    "selection": {
        "object": "documents",
        "fields": [
            {
                "name": "document_type",
                "meaning": "Dokumenttyp",
                "type": "string",
                "role": "dimension",
            }
        ],
        "fixed_filters": [],
    },
    "data_class": "internal",
}
METRIC: dict[str, Any] = {
    "title": "Anzahl Belege",
    "dataset": {"id": "belege", "version": 1},
    "aggregate": "count",
    "field": None,
    "fixed_filters": [],
    "dimensions_allowed": ["document_type"],
    "data_class": "internal",
}
ANALYSIS: dict[str, Any] = {
    "title": "Belege nach Typ",
    "description": "",
    "synonyms": [],
    "metrics": [{"id": "anzahl-belege", "version": 1}],
    "dimensions": ["document_type"],
    "filters": [],
    "chart": "tabelle",
}
SQL_DATASET: dict[str, Any] = {
    **DATASET,
    "title": "Aufträge",
    "source": {
        "catalog_id": "mssql",
        "operation": "query",
        "content_hash": "sha256:" + "c" * 64,
    },
}


def full(template: dict[str, Any]) -> dict[str, Any]:
    return {"description": "", "synonyms": [], **json.loads(json.dumps(template))}


@dataclass
class ArchiveDouble:
    """Documents of the archive with their owner; no default shares (Ä-11)."""

    documents: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"id": n, "title": f"Beleg {n:02d}", "document_type": (n - 1) % 3 + 1, "owner": None}
            for n in range(1, 9)
        ]
    )
    # Persons with a reading right but without the right to add documents.
    no_write: set[str] = field(default_factory=lambda: {DORA})
    uploads: list[dict[str, Any]] = field(default_factory=list)

    def visible(self, sub: str, query: str | None = None) -> list[dict[str, Any]]:
        return [
            doc
            for doc in self.documents
            if doc["owner"] in (None, sub) and (query is None or query in doc["title"])
        ]

    def answer(self, sub: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        if tool == "list_document_types":
            results = [{"id": key, "name": name} for key, name in TYPES.items()]
            return {"count": len(results), "next": None, "previous": None, "results": results}
        if tool == "search_documents":
            docs = self.visible(sub, arguments.get("query"))
            page, size = arguments["page"], arguments["page_size"]
            chunk = docs[(page - 1) * size : page * size]
            results = [{k: v for k, v in doc.items() if k != "owner"} for doc in chunk]
            more = page * size < len(docs)
            return {
                "count": len(docs),
                "next": f"/api/documents/?page={page + 1}" if more else None,
                "previous": None,
                "results": results,
            }
        if tool == "upload_document":
            if sub in self.no_write:
                return None
            content = base64.b64decode(arguments["file_base64"], validate=True)
            number = len(self.documents) + 1
            self.uploads.append({"sub": sub, "arguments": arguments, "content": content})
            # Paperless makes the uploading person the owner and sets no share.
            self.documents.append(
                {"id": number, "title": arguments["title"], "document_type": None, "owner": sub}
            )
            return {"result": TASK}
        return None


def archive_operations(upload_class: str = "internal") -> list[dict[str, Any]]:
    """The archive's catalog operations: two reading tools and the upload."""
    return [
        operation("search_documents", input_schema=PAGING_SCHEMA),
        operation("list_document_types", input_schema=NO_ARGUMENTS),
        operation(
            "upload_document", "write", input_schema=UPLOAD_SCHEMA, data_class_max=upload_class
        ),
    ]


def seed_counted_analysis(store: MemoryStore, owner: str, analysis_id: str) -> None:
    """Dataset `belege`, metric `anzahl-belege` and analysis `analysis_id` of `owner`."""

    async def seed() -> None:
        await store.create("dataset", "belege", NewVersion(full(DATASET), "internal", owner))
        await store.create(
            "metric",
            "anzahl-belege",
            NewVersion(full(METRIC), "internal", owner, (Ref("belege", 1),)),
        )
        await store.create(
            "analysis",
            analysis_id,
            NewVersion(full(ANALYSIS), "internal", owner, (Ref("anzahl-belege", 1),)),
        )

    asyncio.run(seed())
