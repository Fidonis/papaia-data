"""HTTP application of the service `data`.

Health routes, the sign-in of Data's own interface (`papaia_data.identity`),
the definitions: datasets, metrics, analyses (`papaia_data.definitions`),
the review status of metrics under the four-eyes rule of the platform catalog
(`papaia_data.approvals`), the list of sources from the platform catalog,
the protection of the sources and the evidence of every number
(`papaia_data.sources`), the read operations of the catalog entry
`data.metrics` (`papaia_data.catalog`), the module API for the
personal area (`papaia_data.me`), Data's part of the platform inventory
(`papaia_data.inventory`), the pages of the interface in the kit frame
(`papaia_data.ui`), the handover of an analysis version to Studio
(`papaia_data.handover`), Studio's reads of a metric version as the
viewing person and its reports of usages (`papaia_data.handover.fetch`,
`papaia_data.handover.usages`), the proof report of an analysis version in
the archive (`papaia_data.archive`), the task source of "Meine Aufgaben"
with the metric requests (`papaia_data.tasks`), the proposal of a metric
for a question through the model gateway (`papaia_data.suggest`) and the
guided dialog from a question to the handover (`papaia_data.projects`).
The definition store opens with the application (pool and migrations) and
closes with it; the stored limits and locks of the sources apply right after.
The audit outbox (`papaia_data.audit`) is bound to the application's event
loop in between, and its delivery loop to `papaia-audit` runs while the audit
client folder is configured; without usable files in it the rows wait.
With the erasure journal on, the kit's start check runs right after the store
opens (`papaia_data.erasure`): behind the journal the service answers nothing
but its probes until the core applies the journal on the lifecycle listener
(`papaia_data.lifecycle`, mutual TLS, port 8443), which runs as long as the
application does.
Every API route runs the rights check of `papaia_data.authz`; the application
refuses to build when a route has no rule there. Refusals and every other
path are answered by `papaia_data.ui.routes`: the state pages in the frame for
a browser, the `error.v1` envelope otherwise; the interface description routes
of the framework are switched off. Every answer passes the input limits and
gets the protective headers of `papaia_data.hardening`.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from papaia_data import catalog, inventory
from papaia_data.approvals import FourEyes
from papaia_data.archive import api as archive_api
from papaia_data.audit import Outbox
from papaia_data.authz import Access, check_routes
from papaia_data.definitions import api as definitions_api
from papaia_data.definitions.store import Store
from papaia_data.erasure import ErasureState, StartGateMiddleware
from papaia_data.export import api as export_api
from papaia_data.handover import api as handover_api
from papaia_data.handover import fetch as handover_fetch
from papaia_data.handover import usages as handover_usages
from papaia_data.handover.contract import Contract
from papaia_data.handover.studio import Studio
from papaia_data.hardening import harden
from papaia_data.health import HealthMonitor
from papaia_data.identity import routes as identity_routes
from papaia_data.identity.exchange import SelfExchange
from papaia_data.identity.signin import SignIn
from papaia_data.lifecycle import Listener
from papaia_data.me import api as me_api
from papaia_data.me.journal import Journal
from papaia_data.me.store import MeStore
from papaia_data.projects import api as projects_api
from papaia_data.projects import pages as projects_pages
from papaia_data.projects.store import ProjectStore
from papaia_data.sources import EvidenceStore, Readings, SourceGateway
from papaia_data.sources import routes as source_routes
from papaia_data.sources.limit_store import LimitStore
from papaia_data.suggest import api as suggest_api
from papaia_data.suggest.gateway import ModelGateway
from papaia_data.tasks import api as tasks_api
from papaia_data.tasks.store import TaskStore
from papaia_data.ui import routes as ui_routes
from papaia_data.ui.shell import UiContext

_NO_STORE = {"Cache-Control": "no-store"}
# How often the start check asks whether a provisional result is due again.
RECHECK_SECONDS = 60.0


@dataclass(frozen=True)
class Services:
    """What the routes work with; built once at start (`__main__`)."""

    monitor: HealthMonitor
    sign_in: SignIn
    exchange: SelfExchange
    access: Access
    store: Store
    four_eyes: FourEyes
    limits: LimitStore
    sources: SourceGateway
    evidence: EvidenceStore
    ui: UiContext
    contract: Contract
    studio: Studio
    # Browser-facing address of Data: the way back of a handover starts here.
    public_url: str
    me: MeStore
    # Metric requests and pending reviews of "Meine Aufgaben" (papaia_data.tasks).
    tasks: TaskStore
    # The person's projects of the guided dialog (papaia_data.projects).
    projects: ProjectStore
    # The highest data class the CSV export admits (`DATA_EXPORT_CLASS_MAX`, DAT-24-A4).
    export_class_max: str = "internal"
    # Erasure journal of the deletions; None standalone (papaia_data.me.journal).
    journal: Journal | None = None
    # The outbox of data-db that takes every audit row; None only in checks
    # that pass rows elsewhere.
    outbox: Outbox | None = None
    # Client of the model gateway; None: no model, the choice by hand only.
    model: ModelGateway | None = None
    # Start check and replay of the erasure journal; None standalone.
    erasure: ErasureState | None = None
    # mTLS listener of POST /internal/lifecycle; None without its certificate.
    lifecycle: Listener | None = None


@asynccontextmanager
async def _start_check(
    erasure: ErasureState | None, lifecycle: Listener | None
) -> AsyncIterator[None]:
    """Check against the journal before serving; recheck and listen while the application runs."""
    if erasure is None:
        yield
        return
    await erasure.check()
    stop = asyncio.Event()

    async def recheck() -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), RECHECK_SECONDS)
            except TimeoutError:
                await erasure.check_if_due()

    tasks = [asyncio.create_task(recheck())]
    if lifecycle is not None:
        tasks.append(asyncio.create_task(lifecycle.serve()))
    try:
        yield
    finally:
        stop.set()
        if lifecycle is not None:
            lifecycle.stop()
        await asyncio.gather(*tasks)


def _worst(*statuses: str) -> str:
    for status in ("down", "degraded"):
        if status in statuses:
            return status
    return "ok"


@asynccontextmanager
async def _audit(outbox: Outbox | None) -> AsyncIterator[None]:
    """Bind the outbox to the running loop and deliver while the application runs."""
    if outbox is None:
        yield
        return
    outbox.bind()
    stop = asyncio.Event()
    delivery = asyncio.create_task(outbox.run(stop)) if outbox.delivers else None
    try:
        yield
    finally:
        stop.set()
        if delivery is not None:
            await delivery
        outbox.unbind()


def create_app(services: Services) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await services.store.open()
        try:
            services.sources.protection.load(await services.limits.load())
            async with _audit(services.outbox), _start_check(services.erasure, services.lifecycle):
                yield
        finally:
            await services.store.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    monitor = services.monitor
    gate = None if services.erasure is None else services.erasure.gate

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        """Alive when the database answers and the journal is applied; `degraded`
        without the identity service or with a provisional start check."""
        own = await monitor.status()
        status = own if gate is None else _worst(own, gate.health())
        code = 503 if status == "down" else 200
        return JSONResponse({"status": status}, status_code=code, headers=_NO_STORE)

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        """Ready when everything it needs answers and the journal is applied (a
        provisional start check counts as applied, as for the kit)."""
        own = await monitor.status()
        status = own if gate is None else _worst(own, gate.health())
        ready = own == "ok" and (gate is None or gate.ready)
        return JSONResponse(
            {"status": status}, status_code=200 if ready else 503, headers=_NO_STORE
        )

    identity_routes.register(app, services.sign_in, services.exchange, services.access)
    definitions_api.register(
        app,
        services.store,
        services.access,
        services.four_eyes,
        services.tasks,
        services.sources.catalog.declared_class,
    )
    source_routes.register(
        app,
        services.sources.catalog,
        services.access,
        Readings(services.sources, services.evidence),
        gateway=services.sources,
        store=services.limits,
    )
    catalog.register(app, services.store, services.access)
    me_api.register(app, services.me, services.access, services.journal)
    inventory.register(app, services.store, services.access)
    ui_routes.register(app, services.access, services.ui, services.store)
    handover_api.register(app, services)
    handover_fetch.register(app, services)
    handover_usages.register(app, services)
    archive_api.register(app, services)
    export_api.register(app, services)
    suggest_api.register(app, services)
    projects_api.register(app, services)
    projects_pages.register(app, services)
    tasks_api.register(app, services.tasks, services.store, services.access, services.four_eyes)
    check_routes(app)
    if gate is not None:
        # Inside the protective layers of `harden`: the refusal gets their headers.
        app.add_middleware(StartGateMiddleware, gate=gate)
    harden(app)
    return app
