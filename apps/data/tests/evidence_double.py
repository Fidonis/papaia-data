"""Evidence store double in memory, kept as the JSON rows `PostgresEvidence` writes.

The double holds each evidence as its stored record, serialised, so a test can
search everything Data keeps for marker values (DAT-07-A1) the way an operator
searches the database.
"""

from __future__ import annotations

import json

from papaia_data.sources.evidence import Evidence


class MemoryEvidence:
    def __init__(self) -> None:
        self._rows: dict[str, str] = {}

    async def add(self, evidence: Evidence) -> None:
        if evidence.id in self._rows:
            raise ValueError("evidence ids are unique")
        self._rows[evidence.id] = json.dumps(evidence.to_dict(), sort_keys=True)

    async def get(self, evidence_id: str) -> Evidence | None:
        row = self._rows.get(evidence_id)
        return None if row is None else Evidence.from_dict(json.loads(row))

    def dump(self) -> str:
        """Everything stored, as one text to search."""
        return json.dumps(sorted(self._rows.values()))
