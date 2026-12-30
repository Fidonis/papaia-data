"""The rules of the guided dialog, independent of pages and routes (DAT-01; d&a 1.10).

Steps, in this order, with the names of the routes and the stored names of
`data.projects.step`: `question` (frage), `dataset` (datensatz), `metric`
(kennzahl, with the dimension), `preview` (vorschau, with the title),
`confirm` (bestaetigung), `handover` (uebergeben).

- The stored step is the step the person reached. Every step up to it can be
  opened again; a later one leads to it. A choice moves the reached step to
  the step after the page it was made on, so whatever depends on an earlier
  choice is looked at again (DAT-01-A3). One project per way: going back
  and forth never makes a second one.
- The selection holds ids only: dataset and metric (id and version, the
  latest at the time of the choice) and at most one dimension of the
  metric's allowed dimensions, plus the outcome of the proposal for the
  question as a fixed word. No value of a source is ever kept.
- Metrics of a dataset: reviewed before draft before outdated, withdrawn
  never (DAT-01-A4).
- The confirmation saves the choice as the project's analysis; every
  confirmed change is a new version of it (d&a 1.3, `auswertung`). Its id is
  drawn at random at the first confirmation and kept at the project, never
  the project's id: analysis ids share one namespace that anyone may write,
  and a known id taken first would block the project.
- The handover is reachable only while the selection and the title are those
  of the confirmed analysis version; a change after the confirmation leads
  back to the preview, also through the API.

Every write hands one `papaia.audit/1` row with the correlation id, the
project id and the reached step (`step.<name>` in `detail.objects`) to the
trail; never the question, the title or a value.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from starlette.concurrency import run_in_threadpool

from papaia_data.audit import fixed_words
from papaia_data.authz import Caller
from papaia_data.definitions import model
from papaia_data.definitions.api import Definitions, _Refused
from papaia_data.definitions.model import (
    DRAFT,
    OUTDATED,
    REVIEWED,
    WITHDRAWN,
    InvalidDefinition,
    Version,
)
from papaia_data.definitions.store import Conflict, NewVersion, UnknownObject
from papaia_data.me.store import Project
from papaia_data.sources.errors import SourceError
from papaia_data.sources.sql import SqlSource
from papaia_data.suggest.api import Suggestions, question_of
from papaia_data.tasks.rules import line, new_request_id
from papaia_data.tasks.store import NewRequest

if TYPE_CHECKING:
    from papaia_data.app import Services
    from papaia_data.sources.sql import SqlAggregate

__all__ = [
    "STEPS",
    "Dialog",
    "Preview",
    "metric_order",
    "reached",
    "stored_step",
]

STEPS: Final = ("question", "dataset", "metric", "preview", "confirm", "handover")
_STORED: Final = dict(
    zip(
        STEPS,
        ("frage", "datensatz", "kennzahl", "vorschau", "bestaetigung", "uebergeben"),
        strict=True,
    )
)
_SHOWN: Final = {stored: shown for shown, stored in _STORED.items()}
MAX_TITLE: Final = 120
_INPUT: Final = "PK-INPUT-001"
_NOT_FOUND: Final = "PK-ACCESS-001"
_CONFLICT: Final = "PK-CONFLICT-001"
_ORDER: Final = {REVIEWED: 0, DRAFT: 1, OUTDATED: 2}
_SELECTION_KEYS: Final = frozenset({"dataset", "metric", "dimension"})
_PATCH_KEYS: Final = frozenset({"title", "step", "selection"})
_CREATE_KEYS: Final = frozenset({"title", "question"})
_OUTCOMES: Final = ("proposal", "abstained", "discarded", "unavailable")
_WAITING: Final = "wartet_auf_kennzahl"
_IN_STUDIO: Final = "entwurf_in_studio"


def stored_step(step: str) -> str:
    return _STORED[step]


def reached(project: Project) -> str:
    """The step the project reached, by its route name."""
    return _SHOWN[project.step]


def _at_least(project: Project, step: str) -> bool:
    return STEPS.index(reached(project)) >= STEPS.index(step)


def metric_order(metric: Version) -> tuple[int, str, str]:
    """Reviewed before draft before outdated (DAT-01-A4), then by title."""
    return (_ORDER[metric.status], metric.content["title"].casefold(), metric.id)


def title_of(value: object) -> str:
    """A title as the person typed it: one line, 1 to `MAX_TITLE` characters."""
    if not isinstance(value, str):
        raise _Refused(_INPUT, 422)
    cleaned = value.strip()
    if not cleaned or len(cleaned) > MAX_TITLE or line(cleaned, MAX_TITLE) != cleaned:
        raise _Refused(_INPUT, 422)
    return cleaned


def question_or_empty(value: object) -> str:
    """The question of step 1; empty skips it (DAT-01-A2)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    return question_of({"question": value})


def _ref(version: Version) -> dict[str, Any]:
    return {"id": version.id, "version": version.version}


@dataclass(frozen=True)
class Preview:
    """The result of the chosen metric for the person, or the code of why there is none."""

    metric: Version
    dataset: Version
    dimension: str | None
    result: SqlAggregate | None = None
    code: str | None = None


class Dialog:
    """The steps of one person's projects."""

    def __init__(self, services: Services) -> None:
        self.services = services
        self.store = services.store
        self.projects = services.projects
        self.access = services.access
        self.definitions = Definitions(services.store, services.sources.catalog.declared_class)
        self.suggestions = Suggestions(services.store, services.model)
        self.sql = SqlSource(services.sources)

    # --- reads -------------------------------------------------------------------

    async def own(self, caller: Caller, project_id: str) -> Project:
        """The caller's project; anyone else's is the same 404 as one that does not exist."""
        try:
            checked = model.object_id(project_id, "project_id")
        except InvalidDefinition:
            raise _Refused(_NOT_FOUND, 404) from None
        found = await self.projects.get(caller.sub, checked)
        if found is None:
            raise _Refused(_NOT_FOUND, 404)
        return found

    async def datasets(self) -> list[Version]:
        """Every dataset in its latest version, by title."""
        found = await self.store.latest("dataset")
        return sorted(found, key=lambda d: (d.content["title"].casefold(), d.id))

    async def metrics_of(self, dataset_id: str) -> list[Version]:
        """The latest version of every metric of the dataset that is not withdrawn, in order."""
        found = [
            m
            for m in await self.store.latest("metric")
            if m.content["dataset"]["id"] == dataset_id and m.status != WITHDRAWN
        ]
        return sorted(found, key=metric_order)

    async def chosen(self, project: Project, kind: str) -> Version | None:
        ref = project.selection.get(kind)
        if not isinstance(ref, Mapping):
            return None
        return await self.store.version(kind, ref["id"], ref["version"])  # type: ignore[arg-type]

    async def preview(self, caller: Caller, project: Project) -> Preview | None:
        """The numbers of the chosen metric and dimension, read now with the person's rights."""
        metric = await self.chosen(project, "metric")
        if metric is None:
            return None
        ref = metric.content["dataset"]
        dataset = await self.store.version("dataset", ref["id"], ref["version"])
        if dataset is None:
            return None
        dimension = project.selection.get("dimension")
        if metric.status == WITHDRAWN:
            return Preview(metric, dataset, dimension, code="DATA-VERSION-WITHDRAWN")
        try:
            result = await run_in_threadpool(
                self.sql.aggregate,
                caller,
                dataset,
                metric,
                dimensions=[] if dimension is None else [dimension],
                filters=[],
            )
        except SourceError as refused:
            return Preview(metric, dataset, dimension, code=refused.code)
        return Preview(metric, dataset, dimension, result=result)

    # --- writes ------------------------------------------------------------------

    async def _record(self, caller: Caller, operation: str, project: Project) -> None:
        await self.access.record(
            caller,
            operation,
            object_ref={"type": "project", "id": project.id},
            detail=fixed_words({"step": reached(project)}),
        )

    async def _save(self, caller: Caller, operation: str, project: Project) -> Project:
        saved = await self.projects.save(caller.sub, project)
        await self._record(caller, operation, saved)
        return saved

    async def start(
        self, caller: Caller, operation: str, *, question: str, title: str | None
    ) -> Project:
        """A new project at step 1 (with a question) or 2 (without one)."""
        now = datetime.now(UTC)
        project = Project(
            id=f"p-{secrets.token_hex(8)}",
            title=title or (line(question, MAX_TITLE) if question else _untitled(now)),
            step=_STORED["question" if question else "dataset"],
            state="offen",
            question_text=question,
            created_at=now,
            updated_at=now,
        )
        created = await self.projects.create(caller.sub, project)
        await self._record(caller, operation, created)
        return created

    async def suggest(self, caller: Caller, operation: str, project: Project) -> Project:
        """The proposal for the question, kept as a preselection; nothing runs (DAT-05-A1)."""
        answer, words, ref = await self.suggestions.answer(project.question_text)
        await self.access.record(
            caller, "suggest_metric", object_ref=ref, detail=fixed_words(words)
        )
        selection: dict[str, Any] = {"suggestion": words["outcome"]}
        # Without a proposal the choice by hand is offered right away (DAT-01-A2).
        step = "question" if answer["state"] == "proposal" else "dataset"
        if answer["state"] == "proposal":
            found = answer["proposal"]
            selection |= {
                "dataset": {"id": found["dataset"]["id"], "version": found["dataset"]["version"]},
                "metric": {"id": found["metric"]["id"], "version": found["metric"]["version"]},
                "dimension": None if found["dimension"] is None else found["dimension"]["id"],
            }
        changed = replace(project, selection=selection, step=_STORED[step])
        return await self._save(caller, operation, changed)

    async def follow(
        self, caller: Caller, operation: str, project: Project, accept: bool
    ) -> Project:
        """Step 1: take the proposal to the metric step, or choose by hand."""
        if accept and project.selection.get("suggestion") == "proposal":
            target = "metric"
        else:
            target = "dataset"
        return await self._save(caller, operation, replace(project, step=_STORED[target]))

    async def choose_dataset(
        self, caller: Caller, operation: str, project: Project, dataset_id: object
    ) -> Project:
        dataset = await self._dataset(dataset_id)
        selection = dict(project.selection)
        current = selection.get("dataset")
        if not isinstance(current, Mapping) or current.get("id") != dataset.id:
            selection.pop("metric", None)
            selection.pop("dimension", None)
        selection["dataset"] = _ref(dataset)
        changed = replace(project, selection=selection, step=_STORED["metric"])
        return await self._save(caller, operation, changed)

    async def choose_metric(
        self,
        caller: Caller,
        operation: str,
        project: Project,
        choice: tuple[object, object],
    ) -> Project:
        metric_id, dimension = choice
        dataset = project.selection.get("dataset")
        if not isinstance(dataset, Mapping):
            raise _Refused(_INPUT, 422)
        metric, chosen = await self._metric(str(dataset["id"]), metric_id, dimension)
        selection = {**project.selection, "metric": _ref(metric), "dimension": chosen}
        changed = replace(project, selection=selection, step=_STORED["preview"])
        return await self._save(caller, operation, changed)

    async def name(
        self, caller: Caller, operation: str, project: Project, title: object
    ) -> Project:
        """Step 4: the title, then on to the confirmation."""
        if not _at_least(project, "preview"):
            raise _Refused(_INPUT, 422)
        changed = replace(project, title=title_of(title), step=_STORED["confirm"])
        return await self._save(caller, operation, changed)

    async def confirm(self, caller: Caller, operation: str, project: Project) -> Project:
        """Step 5: the choice becomes (a new version of) the project's analysis."""
        if not _at_least(project, "confirm"):
            raise _Refused(_INPUT, 422)
        new = await self._prepared(caller, project)
        if new is None:
            raise _Refused(_INPUT, 422)
        version = await self._analysis(caller, project, new)
        changed = replace(
            project,
            step=_STORED["handover"],
            analysis_id=version.id,
            analysis_version=version.version,
        )
        return await self._save(caller, operation, changed)

    async def handed_over(self, caller: Caller, operation: str, project: Project) -> Project:
        """Studio accepted the analysis: the draft is in Studio."""
        return await self._save(caller, operation, replace(project, state=_IN_STUDIO))

    async def request_metric(self, caller: Caller, project: Project) -> Project:
        """Step 3 without a metric: ask the dataset's responsible person (d&a 1.10, UXA-P04)."""
        dataset = project.selection.get("dataset")
        if not isinstance(dataset, Mapping) or await self.metrics_of(str(dataset["id"])):
            raise _Refused(_INPUT, 422)
        name = line(caller.display_name) if caller.display_name else None
        new = NewRequest(project.id, caller.sub, name or None, str(dataset["id"]))
        request_id = new_request_id()
        ref = {"type": "metric_request", "id": request_id}
        try:
            await self.services.tasks.open_request(request_id, new)
        except Conflict:
            await self.access.record(
                caller, "request_metric", result="error", object_ref=ref, error_code=_CONFLICT
            )
            raise _Refused(_CONFLICT, 409) from None
        except UnknownObject:
            raise _Refused(_NOT_FOUND, 404) from None
        await self.access.record(caller, "request_metric", object_ref=ref)
        return await self.own(caller, project.id)

    async def patch(
        self, caller: Caller, operation: str, project: Project, body: Mapping[str, Any]
    ) -> Project:
        """The API's change: title, selection and a step up to the one the selection allows."""
        if not body or not set(body) <= _PATCH_KEYS:
            raise _Refused(_INPUT, 422)
        changed = project
        if "title" in body:
            changed = replace(changed, title=title_of(body["title"]))
        if "selection" in body:
            changed = await self._selection(changed, body["selection"])
        allowed = await self._allowed(caller, changed)
        if "step" in body:
            step = body["step"]
            if step not in STEPS or STEPS.index(step) > STEPS.index(allowed):
                raise _Refused(_INPUT, 422)
            changed = replace(changed, step=_STORED[step])
        elif STEPS.index(reached(changed)) > STEPS.index(allowed):
            # A changed title after the confirmation leads back to the preview.
            changed = replace(changed, step=_STORED[allowed])
        return await self._save(caller, operation, changed)

    # --- checks ------------------------------------------------------------------

    async def _dataset(self, dataset_id: object) -> Version:
        try:
            checked = model.object_id(dataset_id, "dataset")
        except InvalidDefinition:
            raise _Refused(_INPUT, 422) from None
        found = next((d for d in await self.datasets() if d.id == checked), None)
        if found is None:
            raise _Refused(_INPUT, 422)
        return found

    async def _metric(
        self, dataset_id: str, metric_id: object, dimension: object
    ) -> tuple[Version, str | None]:
        try:
            checked = model.object_id(metric_id, "metric")
        except InvalidDefinition:
            raise _Refused(_INPUT, 422) from None
        metric = next((m for m in await self.metrics_of(dataset_id) if m.id == checked), None)
        if metric is None:
            raise _Refused(_INPUT, 422)
        if dimension in (None, ""):
            return metric, None
        if dimension not in metric.content["dimensions_allowed"]:
            raise _Refused(_INPUT, 422)
        return metric, str(dimension)

    async def _selection(self, project: Project, raw: object) -> Project:
        if not isinstance(raw, Mapping) or not set(raw) <= _SELECTION_KEYS or "dataset" not in raw:
            raise _Refused(_INPUT, 422)
        dataset = await self._dataset(raw["dataset"])
        selection: dict[str, Any] = {"dataset": _ref(dataset)}
        if "suggestion" in project.selection:
            selection["suggestion"] = project.selection["suggestion"]
        step = "metric"
        if "metric" in raw:
            metric, dimension = await self._metric(dataset.id, raw["metric"], raw.get("dimension"))
            selection |= {"metric": _ref(metric), "dimension": dimension}
            step = "preview"
        elif "dimension" in raw:
            raise _Refused(_INPUT, 422)
        return replace(project, selection=selection, step=_STORED[step])

    async def _prepared(self, caller: Caller, project: Project) -> NewVersion | None:
        """The analysis the project's selection and title make; None without a valid one."""
        metric = await self.chosen(project, "metric")
        if metric is None:
            return None
        dimension = project.selection.get("dimension")
        body = {
            "title": project.title,
            "metrics": [_ref(metric)],
            "dimensions": [] if dimension is None else [dimension],
            "chart": "kachel" if dimension is None else "balken",
        }
        try:
            return await self.definitions.prepare("analysis", body, caller)
        except InvalidDefinition:
            return None

    async def _confirmed(self, caller: Caller, project: Project) -> bool:
        """Whether the selection and the title are those of the confirmed analysis version."""
        if project.analysis_id is None or project.analysis_version is None:
            return False
        saved = await self.store.version("analysis", project.analysis_id, project.analysis_version)
        new = await self._prepared(caller, project)
        return saved is not None and new is not None and _same(saved, new)

    async def _allowed(self, caller: Caller, project: Project) -> str:
        """The furthest step the selection allows through the API.

        Confirm and handover only by the confirmation itself: the handover is
        allowed while nothing changed since then, else the preview at most.
        """
        if await self._confirmed(caller, project):
            return "handover"
        if "metric" in project.selection:
            return "preview"
        if "dataset" in project.selection:
            return "metric"
        return "dataset"

    async def _analysis(self, caller: Caller, project: Project, new: NewVersion) -> Version:
        """The project's analysis with this content: the latest version if equal, else a new one.

        The first confirmation draws a random id; later ones add versions to it.
        """

        async def finish(conn: Any, version: Version) -> None:
            row = self.access.row(
                caller,
                "create_analysis" if version.version == 1 else "create_analysis_version",
                object_ref={"type": "analysis", "id": f"{version.id}@{version.version}"},
                data_class=version.data_class,
            )
            await self.access.trail.append(conn, row)

        try:
            if project.analysis_id is None:
                analysis_id = f"a-{secrets.token_hex(8)}"
                return await self.store.create("analysis", analysis_id, new, audit=finish)
            history = await self.store.history("analysis", project.analysis_id)
            if not history or history[0].responsible_sub != caller.sub:
                raise _Refused(_CONFLICT, 409)
            latest = history[-1]
            if _same(latest, new):
                return latest
            return await self.store.add_version(
                "analysis", project.analysis_id, latest.version, new, audit=finish
            )
        except Conflict:
            raise _Refused(_CONFLICT, 409) from None


def _same(saved: Version, new: NewVersion) -> bool:
    """Equal content and data class, as the route of a new version compares them."""
    return saved.content == new.content and saved.data_class == new.data_class


def _untitled(now: datetime) -> str:
    return f"Vorhaben vom {now:%d.%m.%Y}"


def outcome_of(project: Project) -> str | None:
    """The outcome of the proposal for the question, if one was asked."""
    found = project.selection.get("suggestion")
    return found if found in _OUTCOMES else None


def body_of(raw: Mapping[str, Any]) -> tuple[str, str | None]:
    """Question and title of the API's new project."""
    if not set(raw) <= _CREATE_KEYS:
        raise _Refused(_INPUT, 422)
    question = question_or_empty(raw.get("question"))
    title = title_of(raw["title"]) if "title" in raw else None
    return question, title
