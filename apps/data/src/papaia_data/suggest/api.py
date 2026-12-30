"""`POST /api/v1/suggest`: a question becomes a checked proposal (DAT-05, DAT-26; d&a 1.10).

Body `{"question": <text>}`: 1 to `MAX_QUESTION` characters, no control
characters, no other field (422 `PK-INPUT-001`, the model is not asked).

1. The person's list: the latest version of every metric the person may see
   (`visible_metrics`): not withdrawn, its dataset version known. Only the
   question and the titles, descriptions and synonyms of these metrics and the
   names of their allowed dimensions go to the model; no value of a source, no
   technical name of a source, no fixed condition, no person (DAT-05-A5).
2. The model answers through the gateway (`papaia_data.suggest.gateway`) with a
   suggestion document or anything else; `papaia_data.suggest.document` reads
   it strictly.
3. The ids are checked against the person's list: the metric must be in it,
   the dimension must be one of its allowed dimensions. Anything else is
   discarded (DAT-05-A2, A4).

Answers (200, `Cache-Control: no-store`, never a number):

- `state: proposal`: the metric version, its dataset, the dimension, the
  `query` the interface sends once the person confirms (the metric query
  route with the chosen dimension, built from the stored definition and the
  two checked ids only, never from model text) and an `explanation` in plain
  words. Nothing runs before the confirmation (DAT-05-A1).
- `state: manual`: `reason` `abstained` (the model found no metric,
  DAT-05-A3), `discarded` (no usable proposal, DAT-05-A2/A4) or `unavailable`
  (no model, an error or no answer in time, DAT-26-A3), with the datasets the
  person can choose from by hand.

Each request writes one `papaia.audit/1` row with the correlation id and the
outcome as fixed words in `detail.objects` (`outcome.proposal`,
`outcome.abstained`, `outcome.discarded` with `reason.<word>`,
`outcome.unavailable`); never the question, never the model's answer (DAT-05-A4).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from fastapi import Depends, FastAPI, Request
from fastapi.responses import Response

from papaia_data.audit import fixed_words
from papaia_data.authz import Caller
from papaia_data.definitions.api import _json_body, _refusal, _Refused, _reply
from papaia_data.definitions.model import DRAFT, OUTDATED, REVIEWED, WITHDRAWN, Version
from papaia_data.definitions.store import Store
from papaia_data.suggest import document
from papaia_data.suggest.document import Abstain, Invalid, Suggested

if TYPE_CHECKING:
    from papaia_data.app import Services
    from papaia_data.suggest.gateway import ModelGateway

__all__ = ["MAX_QUESTION", "OPERATION", "Visible", "register", "visible_metrics"]

log = logging.getLogger("papaia_data.suggest")

OPERATION: Final = "suggest_metric"
MAX_QUESTION: Final = 500
# Bounds of what goes to the model: enough for the catalogue of one
# installation, small enough for the context of the alias (min_context).
MAX_METRICS: Final = 100
MAX_DESCRIPTION: Final = 300
_INPUT: Final = "PK-INPUT-001"
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f  ]")
_SHOWN_STATUS: Final = {REVIEWED: "geprueft", DRAFT: "ungeprueft", OUTDATED: "veraltet"}
_CHOOSE: Final = "Wählen Sie unten den Datensatz, zu dem Ihre Frage passt."
_UNAVAILABLE: Final = f"Vorschlag nicht verfügbar. {_CHOOSE}"
_CALCULATION: Final = {
    "count": "Anzahl der Zeilen",
    "count_distinct": "Anzahl verschiedener Werte von",
    "sum": "Summe von",
    "avg": "Durchschnitt von",
    "min": "Kleinster Wert von",
    "max": "Größter Wert von",
}
_STATUS_NOTE: Final = {
    DRAFT: "Diese Kennzahl hat noch niemand geprüft. Die Zahlen können sich ändern.",
    OUTDATED: "Diese Kennzahl ist als veraltet markiert.",
}
_INSTRUCTION: Final = (
    "Du ordnest eine Frage genau einer Kennzahl aus der Liste zu. Antworte nur mit einem "
    'JSON-Objekt der Form {"kennzahl": <id oder null>, "dimension": <id oder null>, '
    '"enthaltung": <true oder false>}. Verwende nur ids aus der Liste; die dimension muss '
    "zu der gewählten Kennzahl gehören. Passt keine Kennzahl, antworte mit "
    '{"kennzahl": null, "dimension": null, "enthaltung": true}. Schreibe keinen weiteren '
    "Text und keine Abfrage."
)


@dataclass(frozen=True)
class Visible:
    """A metric the person may see, with its dataset version."""

    metric: Version
    dataset: Version

    def dimensions(self) -> list[dict[str, str]]:
        """Id and name of every allowed dimension, in the metric's order."""
        fields = {f["name"]: f for f in self.dataset.content["selection"]["fields"]}
        return [
            {"id": name, "name": fields[name]["meaning"]}
            for name in self.metric.content["dimensions_allowed"]
            if name in fields
        ]


async def visible_metrics(store: Store) -> list[Visible]:
    """The metrics a person may see, sorted by id: latest versions, none withdrawn.

    Every person with a Data role sees every metric of the catalogue that is
    not withdrawn (d&a 1.2: the source decides on the numbers); a withdrawn
    version is offered to nobody.
    """
    found: list[Visible] = []
    # Most metrics share a few dataset versions: each one is read once.
    datasets: dict[tuple[str, int], Version | None] = {}
    for metric in sorted(await store.latest("metric"), key=lambda v: v.id):
        if metric.status == WITHDRAWN:
            continue
        ref = metric.content["dataset"]
        key = (ref["id"], ref["version"])
        if key not in datasets:
            datasets[key] = await store.version("dataset", *key)
        dataset = datasets[key]
        if dataset is not None:
            found.append(Visible(metric, dataset))
    return found


def question_of(body: Mapping[str, Any]) -> str:
    if set(body) != {"question"}:
        raise _Refused(_INPUT, 422)
    question = body["question"]
    if (
        not isinstance(question, str)
        or not question.strip()
        or len(question) > MAX_QUESTION
        or _CONTROL.search(question)
    ):
        raise _Refused(_INPUT, 422)
    return question.strip()


def messages_for(question: str, listed: Sequence[Visible]) -> list[dict[str, str]]:
    """The request to the model: the question and the visible names, nothing else."""
    catalogue = {
        "frage": question,
        "kennzahlen": [
            {
                "id": item.metric.id,
                "titel": item.metric.content["title"],
                "beschreibung": item.metric.content["description"][:MAX_DESCRIPTION],
                "synonyme": list(item.metric.content["synonyms"]),
                "dimensionen": item.dimensions(),
            }
            for item in listed[:MAX_METRICS]
        ],
    }
    return [
        {"role": "system", "content": _INSTRUCTION},
        {"role": "user", "content": json.dumps(catalogue, ensure_ascii=False)},
    ]


def explanation(item: Visible, dimension: Mapping[str, str] | None) -> str:
    """How the proposal would be calculated, in plain words, from the definition only."""
    metric, dataset = item.metric, item.dataset
    fields = {f["name"]: f for f in dataset.content["selection"]["fields"]}
    head = f"„{metric.content['title']}“"
    if dimension is not None:
        head += f" je „{dimension['name']}“"
    calculation = _CALCULATION[metric.content["aggregate"]]
    measured = fields.get(metric.content["field"] or "")
    if measured is not None:
        calculation += f" „{measured['meaning']}“"
        if measured.get("unit"):
            calculation += f" ({measured['unit']})"
    parts = [
        f"{head}: {calculation} im Datensatz „{dataset.content['title']}“, "
        f"Version {dataset.version}."
    ]
    fixed = len(metric.content["fixed_filters"])
    if fixed == 1:
        parts.append("Es gilt 1 feste Bedingung der Kennzahl.")
    elif fixed > 1:
        parts.append(f"Es gelten {fixed} feste Bedingungen der Kennzahl.")
    if metric.status in _STATUS_NOTE:
        parts.append(_STATUS_NOTE[metric.status])
    parts.append("Ausgeführt wird erst nach Ihrer Bestätigung.")
    return " ".join(parts)


def _proposal(item: Visible, dimension_id: str | None) -> dict[str, Any] | None:
    """The proposal for the checked ids, or None when the dimension is not allowed."""
    dimension = None
    if dimension_id is not None:
        dimension = next((d for d in item.dimensions() if d["id"] == dimension_id), None)
        if dimension is None:
            return None
    metric, dataset = item.metric, item.dataset
    return {
        "metric": {
            "id": metric.id,
            "version": metric.version,
            "title": metric.content["title"],
            "status": _SHOWN_STATUS[metric.status],
        },
        "dataset": {
            "id": dataset.id,
            "version": dataset.version,
            "title": dataset.content["title"],
        },
        "dimension": dimension,
        "query": {
            "method": "POST",
            "path": f"/api/v1/metrics/{metric.id}/versions/{metric.version}/query",
            "body": {"dimensions": [] if dimension is None else [dimension["id"]], "filters": []},
        },
        "explanation": explanation(item, dimension),
    }


def _datasets(listed: Sequence[Visible]) -> list[dict[str, Any]]:
    seen: dict[tuple[str, int], dict[str, Any]] = {}
    for item in listed:
        dataset = item.dataset
        seen.setdefault(
            (dataset.id, dataset.version),
            {"id": dataset.id, "version": dataset.version, "title": dataset.content["title"]},
        )
    return [seen[key] for key in sorted(seen)]


def _manual(reason: str, listed: Sequence[Visible]) -> dict[str, Any]:
    return {
        "state": "manual",
        "reason": reason,
        "message": _UNAVAILABLE if reason == "unavailable" else _CHOOSE,
        "datasets": _datasets(listed),
    }


class Suggestions:
    """The rules of one suggestion, independent of the route."""

    def __init__(self, store: Store, model: ModelGateway | None) -> None:
        self._store = store
        self._model = model

    async def answer(
        self, question: str
    ) -> tuple[dict[str, Any], dict[str, str], dict[str, str] | None]:
        """The answer, the outcome as fixed words (`outcome`, `reason`) and the audited object."""
        listed = await visible_metrics(self._store)
        if self._model is None or not listed:
            return _manual("unavailable", listed), {"outcome": "unavailable"}, None
        schema = {"name": document.SCHEMA_NAME, "schema": document.REQUEST_SCHEMA}
        try:
            content = await self._model.ask(messages_for(question, listed), schema)
        except OSError as failed:
            log.warning("suggestion without model answer: %s", failed)
            return _manual("unavailable", listed), {"outcome": "unavailable"}, None
        read = document.read(content)
        if isinstance(read, Abstain):
            return _manual("abstained", listed), {"outcome": "abstained"}, None
        if isinstance(read, Invalid):
            words = {"outcome": "discarded", "reason": read.reason}
            return _manual("discarded", listed), words, None
        return self._checked(read, listed)

    def _checked(
        self, read: Suggested, listed: Sequence[Visible]
    ) -> tuple[dict[str, Any], dict[str, str], dict[str, str] | None]:
        item = next((v for v in listed if v.metric.id == read.metric), None)
        proposal = None if item is None else _proposal(item, read.dimension)
        if item is None or proposal is None:
            words = {"outcome": "discarded", "reason": "not_visible"}
            return _manual("discarded", listed), words, None
        answer = {"state": "proposal", "confirmation_required": True, "proposal": proposal}
        ref = {"type": "metric", "id": f"{item.metric.id}@{item.metric.version}"}
        return answer, {"outcome": "proposal"}, ref


def register(routes: FastAPI, services: Services) -> None:
    """Add the suggestion route to the application."""
    suggestions = Suggestions(services.store, services.model)
    access = services.access
    guard = access.guard(OPERATION)

    @routes.post("/api/v1/suggest")
    async def suggest(request: Request, caller: Caller = Depends(guard)) -> Response:  # noqa: B008
        try:
            question = question_of(await _json_body(request))
        except _Refused as refused:
            return _refusal(caller, refused)
        answer, words, ref = await suggestions.answer(question)
        await access.record(caller, OPERATION, object_ref=ref, detail=fixed_words(words))
        return _reply(caller, answer)
