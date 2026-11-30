"""Definition store double in memory, with the rules of the PostgreSQL store.

`test_definitions_store.py` runs the same contract tests against this double and
against `PostgresStore` (`make test-db`), so the double cannot drift from it.
"""

from __future__ import annotations

import copy
import dataclasses
import json
from datetime import UTC, datetime
from typing import Any

from papaia_data.definitions.model import DRAFT, OUTDATED, REVIEWED, WITHDRAWN, Kind, Version
from papaia_data.definitions.store import (
    Conflict,
    DashboardUsage,
    Finish,
    Handover,
    InUse,
    NewVersion,
    StatusChange,
    UnknownObject,
    Usage,
    Usages,
    Withdrawn,
)

# The steps the trigger of migration 0002 allows (d&a 1.4).
_STEPS = {(DRAFT, REVIEWED), (REVIEWED, OUTDATED), (DRAFT, WITHDRAWN), (REVIEWED, WITHDRAWN)}
_STEPS |= {(OUTDATED, WITHDRAWN)}

type _State = tuple[
    dict[tuple[str, str], dict[str, Any]],
    dict[tuple[str, str, int], Version],
    list[tuple[str, str, int, str, int]],
]

DATASET: dict[str, Any] = {
    "title": "Aufträge",
    "description": "Auftragspositionen der relationalen Demoquelle",
    "synonyms": ["Bestellungen"],
    "source": {
        "catalog_id": "mcp.mssql",
        "operation": "query",
        "content_hash": "sha256:" + "a" * 64,
    },
    "selection": {
        "object": "sales.orders",
        "fields": [
            {
                "name": "order_value",
                "meaning": "Auftragswert netto",
                "unit": "EUR",
                "type": "decimal",
                "role": "measure",
            },
            {"name": "region", "meaning": "Vertriebsregion", "type": "string", "role": "dimension"},
            {"name": "order_date", "meaning": "Auftragsdatum", "type": "date", "role": "time"},
            {"name": "status", "meaning": "Auftragsstatus", "type": "string", "role": "dimension"},
            {"name": "customer", "meaning": "Kundennummer", "type": "string", "role": "dimension"},
        ],
    },
    "data_class": "internal",
}

METRIC: dict[str, Any] = {
    "title": "Auftragswert",
    "description": "Summe der Auftragswerte",
    "synonyms": ["Umsatz im Auftragseingang"],
    "dataset": {"id": "auftraege", "version": 1},
    "aggregate": "sum",
    "field": "order_value",
    "fixed_filters": [{"field": "status", "op": "ne", "value": "storniert"}],
    "dimensions_allowed": ["region", "order_date"],
    "data_class": "internal",
}

ANALYSIS: dict[str, Any] = {
    "title": "Auftragswert nach Region",
    "metrics": [{"id": "auftragswert", "version": 1}],
    "dimensions": ["region"],
    "filters": [
        {"field": "region", "op": "in", "value": ["Nord", "Süd"], "viewer_changeable": True}
    ],
    "chart": "balken",
}


def body(template: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """A deep copy of a template with top-level changes."""
    result = copy.deepcopy(template)
    result.update(changes)
    return result


class MemoryStore:
    def __init__(self, audit_connection: Any = None) -> None:
        """`audit_connection` is what a write hands to its audit row, as the transaction."""
        self.audit_connection = audit_connection
        self.heads: dict[tuple[str, str], dict[str, Any]] = {}
        self.versions: dict[tuple[str, str, int], Version] = {}
        self.refs: list[tuple[str, str, int, str, int]] = []
        self.handed_over: dict[tuple[str, int], Handover] = {}
        self.used: dict[tuple[str, str], DashboardUsage] = {}
        self.opened = 0
        self.closed = 0

    async def open(self) -> None:
        self.opened += 1

    async def close(self) -> None:
        self.closed += 1

    def _version(self, kind: Kind, object_id: str, number: int, new: NewVersion) -> Version:
        head = self.heads[(kind, object_id)]
        version = Version(
            kind=kind,
            id=object_id,
            version=number,
            status=DRAFT,
            responsible_sub=head["responsible_sub"],
            created_by=new.created_by,
            created_at=datetime.now(UTC),
            # Stored as JSON, as in jsonb.
            data_class=new.data_class,
            content=json.loads(json.dumps(new.content)),
        )
        self.versions[(kind, object_id, number)] = version
        for ref in new.refs:
            self.refs.append((kind, object_id, number, ref.id, ref.version))
        head["latest_version"] = number
        return version

    async def _commit(self, version: Version, audit: Finish | None, saved: _State) -> Version:
        """The audit row as the last step of the write; a failing row undoes the write."""
        if audit is not None:
            try:
                await audit(self.audit_connection, version)
            except BaseException:
                self.heads, self.versions, self.refs = saved
                raise
        return version

    def _saved(self) -> _State:
        heads = {key: dict(head) for key, head in self.heads.items()}
        return heads, dict(self.versions), list(self.refs)

    async def create(
        self, kind: Kind, object_id: str, new: NewVersion, *, audit: Finish | None = None
    ) -> Version:
        if (kind, object_id) in self.heads:
            raise Conflict(object_id)
        saved = self._saved()
        self.heads[(kind, object_id)] = {"responsible_sub": new.created_by, "latest_version": 0}
        return await self._commit(self._version(kind, object_id, 1, new), audit, saved)

    async def add_version(
        self,
        kind: Kind,
        object_id: str,
        base_version: int,
        new: NewVersion,
        *,
        audit: Finish | None = None,
    ) -> Version:
        head = self.heads.get((kind, object_id))
        if head is None:
            raise UnknownObject(object_id)
        if head["latest_version"] != base_version:
            raise Conflict(object_id)
        saved = self._saved()
        version = self._version(kind, object_id, base_version + 1, new)
        return await self._commit(version, audit, saved)

    async def version(self, kind: Kind, object_id: str, version: int) -> Version | None:
        return self.versions.get((kind, object_id, version))

    async def history(self, kind: Kind, object_id: str) -> list[Version]:
        found = [v for (k, i, _), v in self.versions.items() if (k, i) == (kind, object_id)]
        return sorted(found, key=lambda v: v.version)

    async def latest(self, kind: Kind, *, responsible: str | None = None) -> list[Version]:
        return [
            self.versions[(kind, object_id, head["latest_version"])]
            for (k, object_id), head in sorted(self.heads.items())
            if k == kind and responsible in (None, head["responsible_sub"])
        ]

    async def usages(self, metric_id: str, *, responsible: str) -> Usages:
        own: list[Usage] = []
        others = 0
        for kind, object_id, number, ref_id, ref_version in self.refs:
            if kind != "analysis" or ref_id != metric_id:
                continue
            if self.heads[(kind, object_id)]["responsible_sub"] == responsible:
                own.append(Usage(object_id, number, ref_version))
            else:
                others += 1
        return Usages(sorted(own), others)

    async def set_status(
        self,
        kind: Kind,
        object_id: str,
        version: int,
        change: StatusChange,
        *,
        audit: Finish | None = None,
    ) -> Version:
        found = self.versions.get((kind, object_id, version))
        if found is None:
            raise UnknownObject(object_id)
        if found.status != change.expected:
            raise Conflict(object_id)
        if (found.status, change.status) not in _STEPS:
            raise AssertionError("the database refuses this step")
        if (
            kind == "metric"
            and change.status == WITHDRAWN
            and await self.dashboards(object_id, version)
        ):
            raise InUse(object_id)
        changed = dataclasses.replace(found, status=change.status)
        if change.status == REVIEWED:
            if change.self_review and change.by != found.created_by:
                raise AssertionError("the database refuses a self review by someone else")
            changed = dataclasses.replace(
                changed,
                reviewed_by=change.by,
                reviewed_at=datetime.now(UTC),
                self_review=change.self_review,
            )
        saved = self._saved()
        self.versions[(kind, object_id, version)] = changed
        return await self._commit(changed, audit, saved)

    async def handover(self, analysis_id: str, version: int) -> Handover | None:
        return self.handed_over.get((analysis_id, version))

    async def handovers(self, analysis_id: str) -> list[Handover]:
        found = [h for (i, _), h in self.handed_over.items() if i == analysis_id]
        return sorted(found, key=lambda h: h.analysis_version)

    async def open_handover(self, new: Handover) -> Handover:
        key = (new.analysis_id, new.analysis_version)
        # Stored as JSON, as in jsonb.
        stored = dataclasses.replace(new, document=json.loads(json.dumps(new.document)))
        return self.handed_over.setdefault(key, stored)

    async def settle_handover(
        self,
        analysis_id: str,
        version: int,
        state: str,
        *,
        draft_id: str | None,
        draft_url: str | None,
        studio_code: str | None,
    ) -> Handover:
        key = (analysis_id, version)
        if key not in self.handed_over:
            raise UnknownObject(analysis_id)
        settled = dataclasses.replace(
            self.handed_over[key],
            state=state,
            draft_id=draft_id,
            draft_url=draft_url,
            studio_code=studio_code,
        )
        self.handed_over[key] = settled
        return settled

    async def record_usage(self, usage: DashboardUsage) -> DashboardUsage:
        found = self.versions.get(("metric", usage.metric_id, usage.metric_version))
        if found is None:
            raise UnknownObject(usage.metric_id)
        if found.status == WITHDRAWN:
            raise Withdrawn(usage.metric_id)
        if any(
            app == usage.app_id and kept.owner_sub != usage.owner_sub
            for (app, _), kept in self.used.items()
        ):
            raise UnknownObject(usage.app_id)
        key = (usage.app_id, usage.metric_id)
        before = self.used.get(key)
        state = usage.state or (before.state if before else "entwurf_in_studio")
        stored = dataclasses.replace(usage, state=state)
        self.used[key] = stored
        return stored

    async def drop_usages(self, app_id: str, *, owner: str, metric_id: str | None = None) -> int:
        gone = [
            key
            for key, kept in self.used.items()
            if key[0] == app_id and kept.owner_sub == owner and metric_id in (None, key[1])
        ]
        for key in gone:
            del self.used[key]
        return len(gone)

    async def dashboards(self, metric_id: str, version: int | None = None) -> list[DashboardUsage]:
        found = [
            kept
            for (_, metric), kept in self.used.items()
            if metric == metric_id and version in (None, kept.metric_version)
        ]
        return sorted(found, key=lambda u: u.app_id)
