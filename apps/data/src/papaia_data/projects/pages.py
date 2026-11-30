"""Pages of the guided dialog in the kit frame (DAT-01; d&a 1.10, oberflaeche 6.2).

- `GET /ask`: the question (optional), `POST /ask` starts a project with it.
- `GET /projects`: "Meine Vorhaben", the person's projects with step and state.
- `GET /projects/{id}/steps/{step}`: one page per step; a step beyond the
  reached one leads to the reached step.
- `POST /projects/{id}/steps/{step}`: the form of that step.
- `POST /projects/{id}/build-request`: "Baurecht anfragen" at the handover
  step (d&a 1.10 step 5, RE-77).

Without build right in Studio (the person's roles against Studio's surface
in the catalog) the handover step offers no handover: the person stays in
Data with the message `DATA-BUILD-RIGHT` after pattern 8, the button
"Baurecht anfragen" as part 2, and the sentence where to find the analysis.
Studio's own refusal `403 STUDIO-BUILD-001` shows the same message. The
project is never changed by either.

Forms only, no script: every page works with mouse and keyboard alone, and
the only text a person may type is the question and the title (DAT-01-A1);
the search over the datasets is optional. Every form carries the CSRF token
of the session; a form with any other field, or a value that is not on the
page, is refused after pattern 8 and changes nothing.
"""

from __future__ import annotations

import hmac
import logging
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from markupsafe import Markup
from papaia_kit.errors import consequence_text
from starlette.exceptions import HTTPException

from papaia_data.authz import Caller
from papaia_data.definitions.api import _MODULE_CODES, BUILD_RIGHT, _Refused
from papaia_data.definitions.model import DRAFT, OUTDATED, REVIEWED, Version
from papaia_data.handover.api import Failure, hand_over_version, request_build_right
from papaia_data.identity import SESSION_COOKIE
from papaia_data.me.store import Project
from papaia_data.projects.dialog import (
    MAX_TITLE,
    STEPS,
    Dialog,
    Preview,
    outcome_of,
    question_or_empty,
    reached,
)
from papaia_data.suggest.api import MAX_QUESTION, Visible, explanation
from papaia_data.ui import csrf_token, states
from papaia_data.ui.routes import Pages
from papaia_data.ui.shell import display
from papaia_data.ui.templating import render
from papaia_data.ui.texts import load_catalog, text

if TYPE_CHECKING:
    from papaia_data.app import Services

__all__ = ["register"]

log = logging.getLogger("papaia_data.projects")

MAX_FORM: Final = 4096
MAX_SEARCH: Final = 100
_NO_STORE: Final = {"Cache-Control": "no-store"}
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")
_STATUS_KEY: Final = {REVIEWED: "reviewed", DRAFT: "draft", OUTDATED: "outdated"}
# Fields of each step's form besides the CSRF token.
_FIELDS: Final[dict[str, frozenset[str]]] = {
    "question": frozenset({"action"}),
    "dataset": frozenset({"dataset"}),
    "metric": frozenset({"metric", "dimension", "action"}),
    "preview": frozenset({"title"}),
    "confirm": frozenset(),
    "handover": frozenset(),
}


# The server's limits of the dialog's text fields, carried into the fields (PLT-61-A9).
_LIMITS: Final = {"question": MAX_QUESTION, "q": MAX_SEARCH, "title": MAX_TITLE}


def _render(name: str, **values: Any) -> Markup:
    return render(name, limits=_LIMITS, **values)


def _path(project: Project, step: str) -> str:
    return f"/projects/{project.id}/steps/{step}"


def _to(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303, headers=_NO_STORE)


async def _form(request: Request, allowed: frozenset[str]) -> dict[str, str] | None:
    """The fields of a url-encoded form, CSRF checked for a session; None for anything else.

    A bearer request carries no cookie a foreign site could use: it needs no token.
    """
    bearer = request.headers.get("authorization") is not None
    key = None if bearer else request.cookies.get(SESSION_COOKIE)
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if (key is None and not bearer) or media != "application/x-www-form-urlencoded":
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM:
            return None
    try:
        pairs = parse_qsl(body.decode("ascii"), keep_blank_values=True, max_num_fields=5)
    except (UnicodeDecodeError, ValueError):
        return None
    fields = dict(pairs)
    if len(fields) != len(pairs) or not set(fields) <= allowed | {"pk_csrf"}:
        return None
    sent = fields.pop("pk_csrf", "")
    if key is not None and not hmac.compare_digest(sent.encode(), csrf_token(key).encode()):
        return None
    return fields


def _number(value: object, lang: str) -> str:
    amount = Decimal(str(value))
    shown = f"{amount:,.0f}" if amount == amount.to_integral_value() else f"{amount:,.2f}"
    return shown.translate(str.maketrans(",.", ".,")) if lang == "de" else shown


def _fields(dataset: Version) -> dict[str, Mapping[str, Any]]:
    return {f["name"]: f for f in dataset.content["selection"]["fields"]}


class _View:
    """What the step pages show; builds the content of `main`."""

    def __init__(self, services: Services, dialog: Dialog) -> None:
        self.services = services
        self.dialog = dialog

    def steps(self, lang: str, project: Project, current: str) -> list[dict[str, Any]]:
        last = STEPS.index(reached(project))
        return [
            {
                "label": text(lang, f"dialog.step.{name}"),
                "href": _path(project, name) if index <= last else None,
                "current": name == current,
            }
            for index, name in enumerate(STEPS)
        ]

    def base(self, request: Request, project: Project, step: str) -> dict[str, Any]:
        lang = display(request).lang
        key = request.cookies.get(SESSION_COOKIE, "")
        csrf = csrf_token(key) if key else ""
        return {
            "t": load_catalog(lang),
            "lang": lang,
            # The context of the kit's macros: page language and the form token.
            "pk_lang": lang,
            "pk_csrf": csrf,
            "project": project,
            "csrf": csrf,
            "steps": self.steps(lang, project, step),
            "action": _path(project, step),
            "back": _path(project, STEPS[STEPS.index(step) - 1]) if step != "question" else None,
        }

    async def question(self, values: dict[str, Any]) -> Markup:
        project = values["project"]
        outcome = outcome_of(project)
        proposal = None
        if outcome == "proposal":
            metric = await self.dialog.chosen(project, "metric")
            dataset = await self.dialog.chosen(project, "dataset")
            if metric is not None and dataset is not None:
                item = Visible(metric, dataset)
                chosen = project.selection.get("dimension")
                dimension = next((d for d in item.dimensions() if d["id"] == chosen), None)
                proposal = explanation(item, dimension)
        message = None
        if outcome is not None and proposal is None:
            key = "unavailable" if outcome == "unavailable" else "choose"
            message = values["t"][f"dialog.question.{key}"]
        datasets = await self.dialog.datasets() if message else []
        return _render(
            "dialog-question",
            **values,
            proposal=proposal,
            message=message,
            datasets=datasets,
            chosen=None,
            dataset_action=_path(project, "dataset"),
        )

    async def dataset(self, values: dict[str, Any], search: str) -> Markup:
        project = values["project"]
        datasets = await self.dialog.datasets()
        if search:
            wanted = search.casefold()
            datasets = [
                d
                for d in datasets
                if wanted in d.content["title"].casefold()
                or any(wanted in s.casefold() for s in d.content.get("synonyms", []))
            ]
        chosen = project.selection.get("dataset", {}).get("id")
        return _render(
            "dialog-dataset",
            **values,
            datasets=datasets,
            chosen=chosen,
            search=search,
            dataset_action=values["action"],
        )

    async def metric(self, values: dict[str, Any]) -> Markup:
        project, t = values["project"], values["t"]
        dataset = await self.dialog.chosen(project, "dataset")
        if dataset is None:
            raise HTTPException(404)
        chosen = project.selection.get("metric", {}).get("id") or project.preselected_metric
        metrics = []
        for metric in await self.dialog.metrics_of(dataset.id):
            item = Visible(metric, dataset)
            status = _STATUS_KEY[metric.status]
            metrics.append(
                {
                    "id": metric.id,
                    "title": metric.content["title"],
                    "description": metric.content["description"],
                    "status": t[f"dialog.metric.status.{status}"],
                    "status_key": status,
                    "note": t.get(f"dialog.metric.note.{status}"),
                    "options": [
                        {"value": "", "label": t["dialog.metric.whole"]},
                        *({"value": d["id"], "label": d["name"]} for d in item.dimensions()),
                    ],
                    "chosen": metric.id == chosen,
                    "dimension": project.selection.get("dimension")
                    if metric.id == chosen
                    else None,
                }
            )
        return _render(
            "dialog-metric",
            **values,
            dataset=dataset.content["title"],
            metrics=metrics,
            waiting=project.state == "wartet_auf_kennzahl",
        )

    async def preview(self, request: Request, caller: Caller, values: dict[str, Any]) -> Markup:
        project, lang = values["project"], values["lang"]
        shown = await self.dialog.preview(caller, project)
        if shown is None:
            raise HTTPException(404)
        table = self._table(shown, lang)
        error = None
        if shown.code is not None:
            code = _MODULE_CODES.get(shown.code, shown.code)
            catalog = self.services.ui.current_catalog()
            error = states.error(lang, code, caller.correlation_id, catalog).content
        return _render(
            "dialog-preview",
            **values,
            sentence=self._sentence(shown, values["t"]),
            provenance=self._provenance(shown, values["t"], lang),
            error=error,
            table=table,
        )

    def _provenance(self, shown: Preview, t: Mapping[str, str], lang: str) -> dict[str, str] | None:
        """The meta line of the numbers: what was read, through which integration, its reference."""
        if shown.result is None:
            return None
        label, reference = states.reference(lang, shown.result.correlation_id)
        sentence = t["dialog.preview.provenance"].format(
            object=shown.result.object, source=shown.result.catalog_id
        )
        return {"text": sentence, "label": label, "reference": reference}

    def _sentence(self, shown: Preview, t: Mapping[str, str]) -> str:
        title = shown.metric.content["title"]
        dataset = shown.dataset.content["title"]
        if shown.dimension is None:
            return t["dialog.preview.sentence"].format(metric=title, dataset=dataset)
        meaning = _fields(shown.dataset)[shown.dimension]["meaning"]
        return t["dialog.preview.sentence_by"].format(
            metric=title, dimension=meaning, dataset=dataset
        )

    def _table(self, shown: Preview, lang: str) -> dict[str, Any] | None:
        if shown.result is None:
            return None
        fields = _fields(shown.dataset)
        measured = fields.get(shown.metric.content["field"] or "", {})
        value = shown.metric.content["title"]
        if measured.get("unit"):
            value += f" ({measured['unit']})"
        rows = [
            {
                "label": "–"
                if shown.dimension is None or row.dimensions[shown.dimension] is None
                else str(row.dimensions[shown.dimension]),
                "raw": str(row.value),
                "shown": _number(row.value, lang),
            }
            for row in shown.result.rows
        ]
        dimension = None if shown.dimension is None else fields[shown.dimension]["meaning"]
        return {"dimension": dimension, "value": value, "rows": rows}

    async def confirm(self, values: dict[str, Any]) -> Markup:
        project, t = values["project"], values["t"]
        dataset = await self.dialog.chosen(project, "dataset")
        metric = await self.dialog.chosen(project, "metric")
        if dataset is None or metric is None:
            raise HTTPException(404)
        dimension = project.selection.get("dimension")
        status = _STATUS_KEY.get(metric.status)
        shown = metric.content["title"]
        if status:
            shown += f" ({t[f'dialog.metric.status.{status}']})"
        summary = [
            *(
                [(t["dialog.step.question"], project.question_text)]
                if project.question_text
                else []
            ),
            (t["dialog.dataset.label"], dataset.content["title"]),
            (t["dialog.step.metric"], shown),
            (
                t["dialog.metric.dimension"],
                _fields(dataset)[dimension]["meaning"] if dimension else t["dialog.metric.whole"],
            ),
            (t["dialog.preview.title"], project.title),
        ]
        return _render("dialog-confirm", **values, summary=summary)

    async def handover(
        self,
        values: dict[str, Any],
        caller: Caller,
        failure: Markup | None = None,
        *,
        refused: bool = False,
        requested: bool = False,
    ) -> Markup:
        """The handover step; `refused` when Studio refused the build right itself."""
        project = values["project"]
        if project.analysis_id is None or project.analysis_version is None:
            raise HTTPException(404)
        handover = await self.services.store.handover(project.analysis_id, project.analysis_version)
        draft = (
            handover.draft_url if handover is not None and handover.state == "accepted" else None
        )
        studio = self.services.studio
        offered = studio.handover_url() is not None
        no_right = offered and draft is None and (refused or not studio.may_build(caller.roles))
        return _render(
            "dialog-handover",
            **values,
            draft=draft,
            offered=offered,
            studio=states.module_name(values["lang"], "studio"),
            failure=failure,
            build_right=None
            if not no_right or requested
            else self.build_right(values, caller.correlation_id),
            requested=requested,
        )

    def build_right(self, values: dict[str, Any], correlation_id: str) -> Markup:
        """The message `DATA-BUILD-RIGHT` after pattern 8 (d&a 1.10 step 5; RE-70, RE-77)."""
        lang, t = values["lang"], values["t"]
        label, reference = states.reference(lang, correlation_id)
        offer = self.services.studio.build_requests_url() is not None
        contact = states.contact_of(self.services.ui.current_catalog())
        return _render(
            "dialog-build-right",
            **values,
            consequence=consequence_text(lang, "kept", {}),
            request_action=f"/projects/{values['project'].id}/build-request" if offer else None,
            ask=t["dialog.build_right.ask"].format(
                contact=contact or t["dialog.build_right.contact"]
            ),
            label=label,
            reference=reference,
        )


def _search(request: Request, step: str) -> str | None:
    """The search of the dataset step; None for a query the page does not take."""
    if not request.url.query:
        return ""
    pairs = parse_qsl(request.url.query, keep_blank_values=True, max_num_fields=2)
    if step != "dataset" or [k for k, _ in pairs] != ["q"]:
        return None
    value = pairs[0][1].strip()
    if len(value) > MAX_SEARCH or _CONTROL.search(value):
        return None
    return value


def register(app: FastAPI, services: Services) -> None:  # noqa: C901, PLR0915 - the routes of the pages
    """Add the pages of the dialog to the application."""
    access, ui = services.access, services.ui
    pages = Pages(access, ui)
    dialog = Dialog(services)
    view = _View(services, dialog)
    guards = {
        operation: access.guard(operation)
        for operation in (
            "view_ask",
            "ask_question",
            "view_projects",
            "view_project_step",
            "save_project",
            "request_build_right",
        )
    }

    async def own(caller: Caller, project_id: str) -> Project:
        try:
            return await dialog.own(caller, project_id)
        except _Refused:
            raise HTTPException(404) from None

    def show(
        request: Request,
        caller: Caller,
        path: str,
        page: tuple[str, Markup],
        status: int = 200,
    ) -> Response:
        title, content = page
        return pages.show(request, caller, path=path, title=title, content=content, status=status)

    @app.get("/ask")
    def ask_page(request: Request, caller: Caller = Depends(guards["view_ask"])) -> Response:  # noqa: B008
        lang = display(request).lang
        key = request.cookies.get(SESSION_COOKIE, "")
        csrf = csrf_token(key) if key else ""
        content = _render("dialog-ask", t=load_catalog(lang), pk_lang=lang, pk_csrf=csrf)
        return show(request, caller, "/ask", (text(lang, "page.ask.title"), content))

    @app.post("/ask")
    async def ask(request: Request, caller: Caller = Depends(guards["ask_question"])) -> Response:  # noqa: B008
        fields = await _form(request, frozenset({"question"}))
        try:
            if fields is None:
                raise _Refused("PK-INPUT-001", 422)
            question = question_or_empty(fields.get("question"))
        except _Refused as refused:
            await access.record(caller, "ask_question", result="error", error_code=refused.code)
            return pages.invalid(request, caller)
        project = await dialog.start(caller, "ask_question", question=question, title=None)
        if question:
            project = await dialog.suggest(caller, "ask_question", project)
        return _to(_path(project, reached(project) if not question else "question"))

    @app.get("/projects")
    async def projects_page(
        request: Request,
        caller: Caller = Depends(guards["view_projects"]),  # noqa: B008
    ) -> Response:
        lang = display(request).lang
        t = load_catalog(lang)
        rows = [
            {
                "title": p.title,
                "href": _path(p, reached(p)),
                "step": t[f"dialog.step.{reached(p)}"],
                "state": t[f"dialog.state.{p.state}"],
                "updated": p.updated_at,
            }
            for p in await services.projects.mine(caller.sub)
        ]
        content = _render("dialog-projects", t=t, projects=rows)
        return show(request, caller, "/projects", (t["page.projects.title"], content))

    @app.get("/projects/{project_id}/steps/{step}")
    async def step_page(
        request: Request,
        project_id: str,
        step: str,
        caller: Caller = Depends(guards["view_project_step"]),  # noqa: B008
    ) -> Response:
        if step not in STEPS:
            raise HTTPException(404)
        project = await own(caller, project_id)
        search = _search(request, step)
        if search is None:
            return pages.invalid(request, caller)
        if STEPS.index(step) > STEPS.index(reached(project)):
            return _to(_path(project, reached(project)))
        values = view.base(request, project, step)
        content = await _content(request, caller, step, values, search)
        return show(request, caller, "/projects", (values["t"][f"dialog.title.{step}"], content))

    async def _content(
        request: Request, caller: Caller, step: str, values: dict[str, Any], search: str
    ) -> Markup:
        if step == "question":
            return await view.question(values)
        if step == "dataset":
            return await view.dataset(values, search)
        if step == "metric":
            return await view.metric(values)
        if step == "preview":
            return await view.preview(request, caller, values)
        if step == "confirm":
            return await view.confirm(values)
        return await view.handover(values, caller)

    @app.post("/projects/{project_id}/steps/{step}")
    async def step_form(
        request: Request,
        project_id: str,
        step: str,
        caller: Caller = Depends(guards["save_project"]),  # noqa: B008
    ) -> Response:
        if step not in STEPS:
            raise HTTPException(404)
        project = await own(caller, project_id)
        fields = await _form(request, _FIELDS[step])
        try:
            if fields is None or STEPS.index(step) > STEPS.index(reached(project)):
                raise _Refused("PK-INPUT-001", 422)
            if step == "handover":
                return await _hand_over(request, caller, project)
            saved = await _save(caller, project, step, fields)
        except _Refused as refused:
            await access.record(
                caller,
                "save_project",
                result="error",
                object_ref={"type": "project", "id": project.id},
                error_code=refused.code,
            )
            return pages.invalid(request, caller)
        target = step if step == "metric" and fields.get("action") == "request" else reached(saved)
        return _to(_path(saved, target))

    async def _save(caller: Caller, project: Project, step: str, fields: dict[str, str]) -> Project:
        operation = "save_project"
        if step == "question":
            accept = _only(fields, {"action"}).get("action")
            if accept not in {"accept", "manual"}:
                raise _Refused("PK-INPUT-001", 422)
            return await dialog.follow(caller, operation, project, accept == "accept")
        if step == "dataset":
            return await dialog.choose_dataset(
                caller, operation, project, _only(fields, {"dataset"})["dataset"]
            )
        if step == "metric":
            if fields.get("action") == "request":
                _only(fields, {"action"})
                return await dialog.request_metric(caller, project)
            chosen = _only(fields, {"metric", "dimension"})
            return await dialog.choose_metric(
                caller, operation, project, (chosen["metric"], chosen["dimension"])
            )
        if step == "preview":
            return await dialog.name(caller, operation, project, _only(fields, {"title"})["title"])
        return await dialog.confirm(caller, operation, project)

    async def _hand_over(request: Request, caller: Caller, project: Project) -> Response:
        if project.analysis_id is None or project.analysis_version is None:
            raise _Refused("PK-INPUT-001", 422)
        outcome = await hand_over_version(
            services, request, caller, project.analysis_id, project.analysis_version
        )
        if not isinstance(outcome, Failure):
            if project.state != "entwurf_in_studio":
                await dialog.handed_over(caller, "save_project", project)
            return _to(_path(project, "handover"))
        values = view.base(request, project, "handover")
        if outcome.code == BUILD_RIGHT:
            # Data's own message stands for Studio's refusal and for the pre-check.
            content = await view.handover(values, caller, refused=True)
        else:
            content = await view.handover(values, caller, _failure(request, caller, outcome))
        title = values["t"]["dialog.title.handover"]
        return show(request, caller, "/projects", (title, content), outcome.status)

    def _failure(request: Request, caller: Caller, outcome: Failure) -> Markup:
        lang = display(request).lang
        code = _MODULE_CODES.get(outcome.code, outcome.code)
        return states.error(lang, code, caller.correlation_id, ui.current_catalog()).content

    @app.post("/projects/{project_id}/build-request")
    async def build_request(
        request: Request,
        project_id: str,
        caller: Caller = Depends(guards["request_build_right"]),  # noqa: B008
    ) -> Response:
        """Baurecht anfragen: one request to Studio; the project stays as it is."""
        project = await own(caller, project_id)
        fields = await _form(request, frozenset())
        if fields is None or reached(project) != "handover" or project.analysis_id is None:
            await access.record(
                caller,
                "request_build_right",
                result="error",
                object_ref={"type": "project", "id": project.id},
                error_code="PK-INPUT-001",
            )
            return pages.invalid(request, caller)
        outcome = await request_build_right(services, request, caller, project.id)
        values = view.base(request, project, "handover")
        title = values["t"]["dialog.title.handover"]
        if isinstance(outcome, Failure):
            failure = _failure(request, caller, outcome)
            content = await view.handover(values, caller, failure, refused=True)
            return show(request, caller, "/projects", (title, content), outcome.status)
        content = await view.handover(values, caller, requested=True)
        return show(request, caller, "/projects", (title, content))


def _only(fields: Mapping[str, str], names: Sequence[str] | set[str]) -> dict[str, str]:
    """Exactly the fields `names` of a form; anything else is refused."""
    if set(fields) != set(names):
        raise _Refused("PK-INPUT-001", 422)
    return dict(fields)
