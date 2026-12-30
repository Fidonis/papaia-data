"""Roles of Data and the server-side rights check of every API route (d&a 1.2).

Four realm roles from the manifest: `data-member`, `data-author`,
`data-reviewer`, `data-admin` (RE-04). Every API route has one rule in `RULES`:
operation, effect and the roles of which the caller needs one. The check runs
in a dependency of the route, on every request, never in the interface.
`check_routes` refuses an application with a route that has neither a rule nor
a place in `PUBLIC`, so a new route cannot go unchecked. The committed role
matrix `apps/data/role-matrix.json` is `role_matrix()` and is compared in the
tests (DAT-08-A2).

Two ways in:

- `Authorization: Bearer`: the kit check chain (`papaia_kit.authz`) with the
  audience `papaia-data`: signature, issuer, access token type, one audience,
  `azp` in the allow list of the core, persons only (no service account),
  module role and effect. A request with this header is decided by the token
  alone, whatever cookie it carries.
- Otherwise the session of Data's own interface (`papaia-data-ui`): the realm
  roles of its verified access token, kept with the session.

The module API for the personal area (`ME_RULES`, catalog id `data.me`) takes
bearer tokens only and needs no Data role: a person reaches their own data
whatever their roles in Data are (DAT-37, PLT-57). Persons only, audience
`papaia-data`, `azp` in the allow list as for every other route.

The task routes of "Meine Aufgaben" (`TASK_RULES`, catalog id `data.me`)
take bearer tokens of `TASK_CALLERS` only (security 1.4 "Aufgabenquellen",
RE-71). A client whose pairings with Data name only some routes
(`CONFINED`) gets 403 on every other route: `flow-console` reads the task
routes and nothing else, `papaia-me` the module API and the task routes.

Without either the chain refuses with 401. A refusal hands one
`papaia.audit/1` row with `result: denied` to the audit trail
(`papaia_data.audit`, the outbox of `data-db`) before the answer leaves; the
row never holds a token. A refusal before the caller is known names nobody: it
is recorded as the sign-in event `login_failed` (`_refusals`). A browser
without a session is sent to the sign-in; the page "Kein Zugang" (PLT-82) for a
session without the role is rendered in the kit frame by
`papaia_data.ui.routes`, with status 403 and no object list (DAT-08-A4).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from papaia_kit.authz import (
    AUDIT_FORMAT,
    CHAIN_HOLDERS,
    CORRELATION_HEADER,
    ORIGIN_HEADER,
    AuthzDenied,
    AzpAllowList,
    CheckChain,
    Effect,
    IdentityKind,
    ServerConfig,
    bearer_token,
)
from papaia_kit.authz import Request as ChainRequest
from papaia_kit.correlation import accept_correlation_id
from papaia_kit.errors import CONTENT_TYPE, ErrorEnvelope, build_envelope

from papaia_data.audit import Trail, log_trail
from papaia_data.identity import CHAIN_HOLDER, SESSION_COOKIE, UI_CLIENT
from papaia_data.identity.oidc import MAX_TOKEN_LIFETIME, Identity
from papaia_data.identity.signin import Session, SessionStore, safe_next

__all__ = [
    "AUDIENCE",
    "CATALOG_ID",
    "METRICS_ENTRY",
    "ME_CATALOG_ID",
    "ME_RULES",
    "PUBLIC",
    "CONFINED",
    "ROLES",
    "RULES",
    "TASK_CALLERS",
    "TASK_RULES",
    "AccessDenied",
    "AzpAllowList",
    "Caller",
    "Guard",
    "Rule",
    "UndeclaredRoute",
    "check_routes",
    "load_allowlist",
    "role_matrix",
    "wants_html",
]

log = logging.getLogger("papaia_data.authz")

ROLES: Final = ("data-member", "data-author", "data-reviewer", "data-admin")
AUDIENCE: Final = CHAIN_HOLDER
WRITER: Final = "papaia-data"
CATALOG_ID: Final = "data.console"
# The building blocks of the catalog: reads of datasets and metrics (F-D12).
METRICS_ENTRY: Final = "data.metrics"
ME_CATALOG_ID: Final = "data.me"
MATRIX_FORMAT: Final = "papaia-data.role-matrix/1"
_FORBIDDEN: Final = "PK-ACCESS-001"
_UNAUTHENTICATED: Final = "PK-AUTH-001"
_NOT_SIGNED_IN: Final = "login_failed"
_NO_STORE: Final = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

AuditSink = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class Rule:
    """Rights rule of one API route; `catalog_id` is the manifest entry it serves.

    `roles` empty means no Data role is required (`no_role_required` of the
    chain); `bearer_only` refuses the session of Data's own interface.
    """

    method: str
    path: str
    operation: str
    effect: Effect
    roles: frozenset[str]
    catalog_id: str = CATALOG_ID
    bearer_only: bool = False
    # The clients (`azp`) that may call the route at all; None is every released one.
    callers: frozenset[str] | None = None


_EVERY_ROLE: Final = frozenset(ROLES)
# Datasets and metrics are written by authors and read by everyone with a Data
# role; analyses belong to the person who made them (d&a 1.20).
_AUTHOR: Final = frozenset({"data-author"})
_REVIEW: Final = frozenset({"data-reviewer", "data-admin"})
_ADMIN: Final = frozenset({"data-admin"})
# The status of a metric version (d&a 1.4): "geprueft" by a reviewer,
# "veraltet" by a reviewer or the responsible person, "zurueckgezogen" by an
# administrator. The route admits the three; the step is checked in the route.
_STATUS_SETTERS: Final = frozenset({"data-author", "data-reviewer", "data-admin"})


def _definition_rules(plural: str, kind: str, writers: frozenset[str]) -> tuple[Rule, ...]:
    base, item = f"/api/v1/{plural}", f"/api/v1/{plural}/{{{kind}_id}}"
    return (
        Rule("GET", base, f"list_{plural}", Effect.READ, _EVERY_ROLE),
        Rule("POST", base, f"create_{kind}", Effect.WRITE, writers),
        Rule("GET", item, f"read_{kind}", Effect.READ, _EVERY_ROLE),
        Rule("POST", f"{item}/versions", f"create_{kind}_version", Effect.WRITE, writers),
        Rule(
            "GET", f"{item}/versions/{{version}}", f"read_{kind}_version", Effect.READ, _EVERY_ROLE
        ),
    )


RULES: Final[tuple[Rule, ...]] = (
    Rule("GET", "/api/v1/session", "read_session", Effect.READ, _EVERY_ROLE),
    *_definition_rules("datasets", "dataset", _AUTHOR),
    *_definition_rules("metrics", "metric", _AUTHOR),
    Rule(
        "POST",
        "/api/v1/metrics/{metric_id}/versions/{version}/review",
        "review_metric",
        Effect.WRITE,
        _STATUS_SETTERS,
    ),
    Rule(
        "GET", "/api/v1/metrics/{metric_id}/usages", "read_metric_usages", Effect.READ, _EVERY_ROLE
    ),
    # Studio reads a metric version as the viewing person and reports the
    # usages in its apps (d&a 1.11, RE-52); the source decides the numbers.
    Rule(
        "POST",
        "/api/v1/metrics/{metric_id}/versions/{version}/query",
        "query_metric",
        Effect.READ,
        _EVERY_ROLE,
    ),
    Rule("POST", "/api/v1/usages", "record_metric_usage", Effect.WRITE, _EVERY_ROLE),
    Rule("DELETE", "/api/v1/usages", "delete_metric_usage", Effect.DELETE, _EVERY_ROLE),
    *_definition_rules("analyses", "analysis", _EVERY_ROLE),
    # The analysis' owner hands it over in Data's own interface (d&a 1.11).
    Rule(
        "POST",
        "/api/v1/analyses/{analysis_id}/handover",
        "hand_over_analysis",
        Effect.SEND,
        _EVERY_ROLE,
    ),
    Rule(
        "GET",
        "/api/v1/analyses/{analysis_id}/handover",
        "read_analysis_handover",
        Effect.READ,
        _EVERY_ROLE,
    ),
    # The analysis' owner sends its proof report to the archive (d&a 1.13);
    # like the handover, only from Data's own interface (no client is
    # released to send with a token for papaia-data).
    Rule(
        "POST",
        "/api/v1/analyses/{analysis_id}/archive",
        "archive_analysis",
        Effect.SEND,
        _EVERY_ROLE,
    ),
    Rule(
        "GET",
        "/api/v1/analyses/{analysis_id}/archive",
        "read_archive_targets",
        Effect.READ,
        _EVERY_ROLE,
    ),
    # The analysis' owner exports its result as CSV, up to the class the
    # administration admits for export; the route checks owner and class (d&a 1.14).
    Rule(
        "GET",
        "/api/v1/analyses/{analysis_id}/export",
        "read_export_offer",
        Effect.READ,
        _EVERY_ROLE,
    ),
    Rule(
        "GET",
        "/api/v1/analyses/{analysis_id}/export/csv",
        "export_analysis",
        Effect.READ,
        _EVERY_ROLE,
    ),
    # Dataset and metric versions without values in the exchange format (d&a 1.14).
    Rule("GET", "/api/v1/definitions/export", "export_definitions", Effect.READ, _EVERY_ROLE),
    # A question becomes a proposal of a metric and a dimension (d&a 1.10,
    # DAT-05): the question goes to the model gateway (a send, one audit row
    # each); nothing is stored and nothing runs before the person confirms.
    Rule("POST", "/api/v1/suggest", "suggest_metric", Effect.SEND, _EVERY_ROLE),
    # Metric requests (d&a 1.10, RE-53): the owner of a project asks, a
    # recipient refuses; the route checks owner and recipient.
    Rule(
        "POST",
        "/api/v1/projects/{project_id}/metric-request",
        "request_metric",
        Effect.WRITE,
        _EVERY_ROLE,
    ),
    Rule(
        "POST",
        "/api/v1/metric-requests/{request_id}/refuse",
        "refuse_metric_request",
        Effect.WRITE,
        frozenset({"data-author", "data-admin"}),
    ),
    # The guided dialog (d&a 1.10, DAT-01): projects belong to the person who
    # made them; the route checks the owner on every request.
    Rule("GET", "/api/v1/projects", "list_projects", Effect.READ, _EVERY_ROLE),
    Rule("POST", "/api/v1/projects", "create_project", Effect.WRITE, _EVERY_ROLE),
    Rule("GET", "/api/v1/projects/{project_id}", "read_project", Effect.READ, _EVERY_ROLE),
    Rule("PATCH", "/api/v1/projects/{project_id}", "update_project", Effect.WRITE, _EVERY_ROLE),
    Rule("GET", "/api/v1/sources", "list_sources", Effect.READ, _EVERY_ROLE),
    # Protection of the source systems (d&a 1.7, GV-14): administrators only.
    Rule(
        "GET",
        "/api/v1/sources/{source_id}/protection",
        "read_source_protection",
        Effect.READ,
        _ADMIN,
    ),
    Rule("PUT", "/api/v1/sources/{source_id}/limits", "set_source_limits", Effect.WRITE, _ADMIN),
    Rule("POST", "/api/v1/sources/{source_id}/lock", "lock_source", Effect.WRITE, _ADMIN),
    Rule("POST", "/api/v1/sources/{source_id}/unlock", "unlock_source", Effect.WRITE, _ADMIN),
    # Data's part of the platform inventory (OPS-24): the administration only.
    Rule("GET", "/api/v1/inventory", "read_inventory", Effect.READ, _ADMIN),
    # Evidence of a number and its fresh sample: the person's own only, checked
    # in the route (d&a 1.8). The sample is a read with the selection in the body.
    Rule("GET", "/api/v1/evidence/{evidence_id}", "read_evidence", Effect.READ, _EVERY_ROLE),
    Rule(
        "POST",
        "/api/v1/evidence/{evidence_id}/sample",
        "read_evidence_sample",
        Effect.READ,
        _EVERY_ROLE,
    ),
    # Pages of the interface (papaia_data.ui; oberflaeche 6.2, RE-78).
    Rule("GET", "/", "view_overview", Effect.READ, _EVERY_ROLE),
    Rule("GET", "/catalog", "view_catalog", Effect.READ, _EVERY_ROLE),
    Rule("GET", "/reviews", "view_reviews", Effect.READ, _REVIEW),
    Rule("GET", "/admin/integrations", "view_admin_integrations", Effect.READ, _ADMIN),
    Rule("GET", "/admin/settings", "view_admin_settings", Effect.READ, _ADMIN),
    Rule("GET", "/help", "view_help", Effect.READ, _EVERY_ROLE),
    # The kit's specimen page in Data's frame (interface spec 3.5), read by its checks.
    Rule("GET", "/_kit/specimen", "view_specimen", Effect.READ, _EVERY_ROLE),
    Rule("GET", "/ask", "view_ask", Effect.READ, _EVERY_ROLE),
    Rule("POST", "/ask", "ask_question", Effect.WRITE, _EVERY_ROLE),
    Rule("GET", "/projects", "view_projects", Effect.READ, _EVERY_ROLE),
    Rule(
        "GET",
        "/projects/{project_id}/steps/{step}",
        "view_project_step",
        Effect.READ,
        _EVERY_ROLE,
    ),
    Rule("POST", "/projects/{project_id}/steps/{step}", "save_project", Effect.WRITE, _EVERY_ROLE),
    # "Baurecht anfragen" at the handover step (d&a 1.10 step 5, RE-77): a send
    # to Studio with the person's own session; the route checks the owner.
    Rule(
        "POST",
        "/projects/{project_id}/build-request",
        "request_build_right",
        Effect.SEND,
        _EVERY_ROLE,
    ),
    # Forms of the kit frame (oberflaeche 2.3).
    Rule("POST", "/_kit/sidebar", "set_sidebar", Effect.WRITE, _EVERY_ROLE),
    Rule("POST", "/_kit/appearance", "open_appearance", Effect.READ, _EVERY_ROLE),
    Rule("POST", "/_kit/language", "open_language", Effect.READ, _EVERY_ROLE),
    # Operations of the catalog entry `data.metrics`; their names are the
    # operation names of the manifest (DAT-14-A1).
    Rule(
        "GET",
        "/api/v1/catalog/datasets",
        "find_dataset",
        Effect.READ,
        _EVERY_ROLE,
        METRICS_ENTRY,
    ),
    Rule(
        "GET",
        "/api/v1/catalog/datasets/{dataset_id}/metrics",
        "list_metrics",
        Effect.READ,
        _EVERY_ROLE,
        METRICS_ENTRY,
    ),
)
_ME_BASE: Final = "/api/v1/me"


def _me_rule(method: str, path: str, operation: str, effect: Effect) -> Rule:
    return Rule(method, path, operation, effect, frozenset(), ME_CATALOG_ID, bearer_only=True)


# Module API for the personal area, contract version 2 (`papaia_data.me`).
ME_RULES: Final[tuple[Rule, ...]] = (
    _me_rule("GET", _ME_BASE, "me_read", Effect.READ),
    _me_rule("PUT", f"{_ME_BASE}/{{group}}", "me_replace_settings", Effect.WRITE),
    _me_rule("GET", f"{_ME_BASE}/data/summary", "me_read_summary", Effect.READ),
    _me_rule("GET", f"{_ME_BASE}/data/export", "me_export", Effect.READ),
    _me_rule("POST", f"{_ME_BASE}/data/projects/erase", "me_erase_projects", Effect.DELETE),
)
ME_CLIENT: Final = "papaia-me"
FLOW_CONSOLE: Final = "flow-console"
STUDIO_GATEWAY: Final = "papaia-studio-gateway"
# Readers of "Meine Aufgaben" with a person's token (security 1.4, RE-71).
TASK_CALLERS: Final = frozenset({ME_CLIENT, FLOW_CONSOLE, STUDIO_GATEWAY})
TASK_RULES: Final[tuple[Rule, ...]] = tuple(
    Rule(
        "GET",
        path,
        operation,
        Effect.READ,
        frozenset(),
        ME_CATALOG_ID,
        bearer_only=True,
        callers=TASK_CALLERS,
    )
    for path, operation in (
        (f"{_ME_BASE}/tasks", "me_read_tasks"),
        (f"{_ME_BASE}/tasks/summary", "me_read_task_summary"),
    )
)
# Clients whose pairings with Data carry only these routes; any other answers
# 403. Studio's gateway has further pairings (DAT-18 to DAT-20) and is not here.
CONFINED: Final[dict[str, frozenset[tuple[str, str]]]] = {
    FLOW_CONSOLE: frozenset((r.catalog_id, r.operation) for r in TASK_RULES),
    ME_CLIENT: frozenset((r.catalog_id, r.operation) for r in (*ME_RULES, *TASK_RULES)),
}
# Routes without the check, and why. No API route is among them.
PUBLIC: Final[tuple[tuple[str, str, str], ...]] = (
    ("GET", "/healthz", "health state only, no content"),
    ("GET", "/readyz", "health state only, no content"),
    ("GET", "/auth/login", "starts the sign-in of papaia-data-ui"),
    ("GET", "/auth/callback", "finishes the sign-in of papaia-data-ui"),
    ("POST", "/auth/logout", "ends the caller's own session"),
    ("GET", "/review", "moved permanently to /reviews, no content"),
    ("GET", "/_kit/brand/logo", "logo of the installation pinned by the catalog, no content"),
    ("GET", "/_kit/{version}/{folder}/{name}", "stylesheet, script, symbols, fonts of the kit"),
)


def role_matrix() -> dict[str, Any]:
    """The matrix as committed in `apps/data/role-matrix.json`."""
    return {
        "format": MATRIX_FORMAT,
        "audience": AUDIENCE,
        "roles": list(ROLES),
        "routes": [
            {
                "method": rule.method,
                "path": rule.path,
                "operation": rule.operation,
                "catalog_id": rule.catalog_id,
                "effect": rule.effect.value,
                "roles": [role for role in ROLES if role in rule.roles],
            }
            for rule in RULES
        ],
        "me_routes": [
            {
                "method": rule.method,
                "path": rule.path,
                "operation": rule.operation,
                "effect": rule.effect.value,
            }
            for rule in ME_RULES
        ],
        "task_routes": [
            {
                "method": rule.method,
                "path": rule.path,
                "operation": rule.operation,
                "effect": rule.effect.value,
                "callers": sorted(rule.callers or ()),
            }
            for rule in TASK_RULES
        ],
        "confined": {azp: sorted(op for _, op in allowed) for azp, allowed in CONFINED.items()},
        "public": [{"method": m, "path": p, "reason": r} for m, p, r in PUBLIC],
    }


class UndeclaredRoute(RuntimeError):  # noqa: N818 - a refused application, named as in RULES
    """A route of the application is served without a rule or without the check."""


@dataclass(frozen=True)
class Caller:
    """The person a request acts for, after the check.

    The verified token of a bearer request (`token`) or the session of Data's
    own interface (`session`) is kept for the exchange towards a source only;
    it lives as long as the request and is never shown or compared.
    """

    sub: str
    roles: frozenset[str]
    azp: str
    expires_at: int
    correlation_id: str
    person: bool = True
    session: Session | None = field(default=None, repr=False, compare=False)
    token: str | None = field(default=None, repr=False, compare=False)
    # Name for the frame, from the ID token of the session; None by bearer token.
    display_name: str | None = None
    # Identity part of an audit row for a write (papaia.audit/1). A session is
    # a person by Data's own UI client; a bearer token carries what the chain
    # verified (kind, service account, audience, origin of the chain).
    identity_kind: str = "person"
    service_account: str | None = None
    aud: str | None = None
    origin_azp: str | None = None
    origin_source: str = "azp"
    origin_asserted_by: str | None = None
    # Time of the sign-in (`auth_time` of the token); None for a session of the
    # interface or a token without it.
    auth_time: int | None = None


class AccessDenied(Exception):  # noqa: N818 - outcome of the check, answered as 401/403
    def __init__(self, envelope: ErrorEnvelope) -> None:
        super().__init__(envelope.code)
        self.envelope = envelope


def _refusals(sink: AuditSink) -> AuditSink:
    """`sink` for the rows of the check chain, in the form the audit format takes (#16).

    The chain writes every refusal as the event `operation`, which must name
    `sub`, `identity_kind` and `azp`. Without a valid token it knows no caller
    or only a part of one. Such a refusal is recorded as `login_failed`, the
    event of the format for a request nobody is signed in to; it keeps the
    operation, the error code and what the chain does know. No field is made up.
    """

    def hand_over(row: dict[str, Any]) -> None:
        if row["result"] == "denied" and None in (row["sub"], row["identity_kind"], row["azp"]):
            row = {**row, "event": _NOT_SIGNED_IN}
        sink(row)

    return hand_over


def timestamp(now: float) -> str:
    moment = datetime.fromtimestamp(now, UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


class FileAllowList(AzpAllowList):
    """The core's `azp-allowlist.json` as the realm sync keeps it: a file it replaces
    after every change of the pairings, in a folder Data mounts read-only (Data #2).

    The file is read again when it is replaced (inode, size or modification time
    change). While it is missing, a folder, unreadable, invalid or releasing the
    chain holder, nobody is released (fail closed) and the log names the reason
    once per change; the service never stops for it.
    """

    _path: Path
    _audience: str
    _stamp: object
    _lock: threading.Lock

    def __init__(self, path: Path, *, audience: str = AUDIENCE) -> None:
        object.__setattr__(self, "audiences", MappingProxyType({}))
        object.__setattr__(self, "_path", path)
        object.__setattr__(self, "_audience", audience)
        object.__setattr__(self, "_stamp", None)
        object.__setattr__(self, "_lock", threading.Lock())
        self.refresh()

    def _now_stamp(self) -> object:
        try:
            info = os.stat(self._path)
        except FileNotFoundError:
            return "missing"
        except OSError as exc:
            return f"error {exc.errno}"
        return (info.st_ino, info.st_size, info.st_mtime_ns)

    def refresh(self) -> None:
        """Read the file again when it changed since the last read."""
        stamp = self._now_stamp()
        with self._lock:
            if stamp == self._stamp:
                return
            object.__setattr__(self, "_stamp", stamp)
            audiences: Mapping[str, Mapping[str, frozenset[Effect]]] = MappingProxyType({})
            try:
                loaded = AzpAllowList.from_file(self._path)
                if CHAIN_HOLDERS & set(loaded.clients(self._audience)):
                    raise ValueError("it releases the chain holder, which no list may")
                audiences = loaded.audiences
                log.info("allow list read: path=%s", self._path)
            except FileNotFoundError:
                log.warning(
                    "allow list missing: path=%s; every bearer token is refused", self._path
                )
            except IsADirectoryError:
                log.warning(
                    "allow list is a folder: path=%s; every bearer token is refused (mount the"
                    " folder of the list, not the file)",
                    self._path,
                )
            except (OSError, ValueError) as exc:
                log.warning(
                    "allow list not usable: path=%s (%s); every bearer token is refused",
                    self._path,
                    exc,
                )
            object.__setattr__(self, "audiences", audiences)

    def clients(self, audience: str) -> Mapping[str, frozenset[Effect]]:
        self.refresh()
        return super().clients(audience)


def load_allowlist(path: Path) -> AzpAllowList:
    """The core's `azp-allowlist.json`, read again when the core replaces it; while it
    is missing or not usable nobody is released (fail closed)."""
    return FileAllowList(path)


class Access:
    """Runs the check of one rule for one request."""

    def __init__(
        self,
        *,
        chain: CheckChain,
        sessions: SessionStore,
        trail: Trail,
        clock: Callable[[], float],
    ) -> None:
        self._chain = chain
        self._sessions = sessions
        self.trail = trail
        self._clock = clock
        # An operation name is unique within its catalog entry (V-03).
        self._by_operation = {
            (rule.catalog_id, rule.operation): rule for rule in (*RULES, *ME_RULES, *TASK_RULES)
        }

    @classmethod
    def build(
        cls,
        *,
        identity: Identity,
        allowlist: AzpAllowList,
        sessions: SessionStore,
        trail: Trail | None = None,
        clock: Callable[[], float] = time.time,
    ) -> Access:
        """ValueError when the configuration cannot run the chain (for example http issuer).

        `trail` takes every row; the service passes the outbox of `data-db`.
        Without one the rows go to the log `papaia_data.audit` only.
        """
        trail = trail or log_trail()
        config = ServerConfig(
            audience=AUDIENCE,
            issuer=identity.issuer,
            trust="addon",
            writer=WRITER,
            allowlist=allowlist,
        )
        # Step 5 (revocation list) stays off until the kit's signed loader
        # exists; a session ends with its token (at most 300 s) meanwhile.
        # The chain runs in a worker thread (a dependency without `async`): its
        # refusals go through the trail's blocking sink.
        audit = _refusals(trail.sink)
        chain = CheckChain(config, identity.keys, audit=audit, revocations=None, clock=clock)
        return cls(chain=chain, sessions=sessions, trail=trail, clock=clock)

    def now(self) -> float:
        return self._clock()

    def guard(self, operation: str, catalog_id: str = CATALOG_ID) -> Guard:
        """Dependency of the route of `operation` of the entry; KeyError for an unknown one."""
        return Guard(self, self._by_operation[(catalog_id, operation)])

    def check(self, request: Request, rule: Rule) -> Caller:
        cid = accept_correlation_id(request.headers.get(CORRELATION_HEADER))
        authorization = request.headers.get("authorization")
        if authorization is None and not rule.bearer_only:
            session = self._sessions.get(request.cookies.get(SESSION_COOKIE))
            if session is not None:
                return self._session_caller(session, rule, cid)
        chain_request = ChainRequest(
            rule.catalog_id,
            rule.operation,
            rule.effect,
            correlation_id=cid,
            origin_header=request.headers.get(ORIGIN_HEADER),
            no_role_required=not rule.roles,
            roles=rule.roles,
        )
        try:
            principal = self._chain.check(bearer_token(authorization) or "", chain_request)
        except AuthzDenied as denied:
            raise AccessDenied(denied.envelope) from None
        if principal.expires_at - principal.issued_at > MAX_TOKEN_LIFETIME:
            # The kit chain checks the times, not the lifetime (DAT-27-A5).
            row = self._row(principal.sub, principal.azp, rule, cid, _UNAUTHENTICATED)
            row.update(identity_kind=principal.identity_kind.value, aud=principal.audience)
            self.trail.sink(row)
            raise AccessDenied(build_envelope(_UNAUTHENTICATED, correlation_id=cid))
        verified = principal.audit_fields()
        caller = Caller(
            sub=principal.sub,
            roles=principal.roles,
            azp=principal.azp,
            expires_at=principal.expires_at,
            correlation_id=cid,
            person=principal.identity_kind is IdentityKind.PERSON,
            token=bearer_token(authorization),
            identity_kind=verified["identity_kind"],
            service_account=verified["service_account"],
            aud=verified["aud"],
            origin_azp=verified["origin_azp"],
            origin_source=verified["origin_source"],
            origin_asserted_by=verified["origin_asserted_by"],
            auth_time=principal.auth_time,
        )
        confined = CONFINED.get(caller.azp)
        if (rule.callers is not None and caller.azp not in rule.callers) or (
            confined is not None and (rule.catalog_id, rule.operation) not in confined
        ):
            # A released client outside its pairings (security 1.4): refused like a missing role.
            # The check runs in a worker thread: the row goes through the trail's blocking sink.
            refusal = self.row(
                caller,
                rule.operation,
                result="denied",
                error_code=_FORBIDDEN,
                catalog_id=rule.catalog_id,
            )
            self.trail.sink(refusal)
            raise AccessDenied(build_envelope(_FORBIDDEN, correlation_id=cid, status=403))
        return caller

    def signed_in(self, request: Request) -> Caller | None:
        """The person of a request's valid session, for the frame of a state page only.

        Display only: it grants nothing and checks no rule. None for a request
        with an `Authorization` header or without a valid session.
        """
        if request.headers.get("authorization") is not None:
            return None
        session = self._sessions.get(request.cookies.get(SESSION_COOKIE))
        if session is None:
            return None
        cid = accept_correlation_id(request.headers.get(CORRELATION_HEADER))
        return _person(session, cid)

    def _session_caller(self, session: Session, rule: Rule, cid: str) -> Caller:
        if session.roles & rule.roles:
            return _person(session, cid)
        # The same row the chain writes for a missing role (step 6).
        self.trail.sink(self._row(session.sub, UI_CLIENT, rule, cid, _FORBIDDEN))
        raise AccessDenied(build_envelope(_FORBIDDEN, correlation_id=cid, status=403))

    async def record(
        self,
        caller: Caller,
        operation: str,
        *,
        result: str = "allowed",
        object_ref: dict[str, str] | None = None,
        data_class: str | None = None,
        error_code: str | None = None,
        detail: Mapping[str, Any] | None = None,
        catalog_id: str = CATALOG_ID,
    ) -> None:
        """Write the row of `row(...)` in a transaction of its own; for a row without an effect."""
        await self.trail.record(
            self.row(
                caller,
                operation,
                result=result,
                object_ref=object_ref,
                data_class=data_class,
                error_code=error_code,
                detail=detail,
                catalog_id=catalog_id,
            )
        )

    def row(
        self,
        caller: Caller,
        operation: str,
        *,
        result: str = "allowed",
        object_ref: dict[str, str] | None = None,
        data_class: str | None = None,
        error_code: str | None = None,
        detail: Mapping[str, Any] | None = None,
        catalog_id: str = CATALOG_ID,
    ) -> dict[str, Any]:
        """One `papaia.audit/1` row of an operation the check let through.

        The row names the object by type and id only; never a title, a value
        or a token (contract audit.md). `detail` carries fixed flags and
        counters only, such as `selbstfreigabe` (E-18) or `count`.
        """
        rule = self._by_operation[(catalog_id, operation)]
        row = self._row(caller.sub, caller.azp, rule, caller.correlation_id, error_code)
        row.update(
            result=result,
            identity_kind=caller.identity_kind,
            service_account=caller.service_account,
            aud=caller.aud,
            origin_azp=caller.origin_azp or caller.azp,
            origin_source=caller.origin_source,
            origin_asserted_by=caller.origin_asserted_by,
            object_ref=object_ref,
            data_class=data_class,
        )
        if detail:
            row["detail"] = dict(detail)
        return row

    async def deny(
        self, caller: Caller, operation: str, error_code: str, catalog_id: str = CATALOG_ID
    ) -> None:
        """The `denied` row of a refusal after the check (the caller's own rights)."""
        await self.record(
            caller, operation, result="denied", error_code=error_code, catalog_id=catalog_id
        )

    def _row(
        self, sub: str, azp: str, rule: Rule, cid: str, error_code: str | None
    ) -> dict[str, Any]:
        """Row of a session request (a person by Data's UI client); `record` adds a token's."""
        return {
            "format": AUDIT_FORMAT,
            "time": timestamp(self._clock()),
            "correlation_id": cid,
            "writer": WRITER,
            "result": "allowed" if error_code is None else "denied",
            "event": "operation",
            "role": "server",
            "sub": sub,
            "identity_kind": "person",
            "service_account": None,
            "azp": azp,
            "aud": None,
            "origin_azp": azp,
            "origin_source": "azp",
            "origin_asserted_by": None,
            "catalog_id": rule.catalog_id,
            "operation": rule.operation,
            "effect": rule.effect.value,
            "error_code": error_code,
        }


def _person(session: Session, cid: str) -> Caller:
    return Caller(
        sub=session.sub,
        roles=session.roles,
        azp=UI_CLIENT,
        expires_at=int(session.expires_at),
        correlation_id=cid,
        display_name=session.display_name or None,
        session=session,
    )


class Guard:
    """FastAPI dependency that runs the check of one rule; returns the `Caller`."""

    def __init__(self, access: Access, rule: Rule) -> None:
        self.access = access
        self.rule = rule

    def __call__(self, request: Request) -> Caller:
        return self.access.check(request, self.rule)


def wants_html(request: Request) -> bool:
    """True when the best match of `Accept` is `text/html` (a browser page load)."""
    best, best_q = "", -1.0
    for item in request.headers.get("accept", "")[:1024].split(","):
        media, *params = (part.strip() for part in item.split(";"))
        q = 1.0
        for param in params:
            name, _, value = param.partition("=")
            if name.strip() == "q":
                try:
                    q = float(value)
                except ValueError:
                    q = 0.0
        if q > best_q:
            best, best_q = media.lower(), q
    return best == "text/html"


def denial_response(request: Request, denied: AccessDenied) -> Response:
    """401 or 403 as an `error.v1` envelope; a browser without a session signs in."""
    envelope = denied.envelope
    headers = {**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id}
    if (
        envelope.status == 401  # noqa: PLR2004 - HTTP status
        and request.method == "GET"
        and request.headers.get("authorization") is None
        and wants_html(request)
    ):
        # A browser without a session signs in and comes back to the page.
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        query = urlencode({"next": safe_next(path)})
        return RedirectResponse(f"/auth/login?{query}", status_code=303, headers=headers)
    if envelope.status == 401:  # noqa: PLR2004 - HTTP status
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**headers, **envelope.http_headers()},
        media_type=CONTENT_TYPE,
    )


def check_routes(app: FastAPI) -> None:
    """Refuse an application whose routes and `RULES`/`PUBLIC` disagree."""
    public = {(method, path) for method, path, _ in PUBLIC}
    rules = {(rule.method, rule.path): rule for rule in (*RULES, *ME_RULES, *TASK_RULES)}
    served: set[tuple[str, str]] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            raise UndeclaredRoute(f"{getattr(route, 'path', route)}: not an API route")
        for method in sorted(route.methods or ()):
            key = (method, route.path)
            served.add(key)
            if key in public:
                continue
            rule = rules.get(key)
            if rule is None:
                raise UndeclaredRoute(f"{method} {route.path}: no rule in the role matrix")
            guards = [
                dependency.call
                for dependency in route.dependant.dependencies
                if isinstance(dependency.call, Guard)
            ]
            if [guard.rule for guard in guards] != [rule]:
                raise UndeclaredRoute(f"{method} {route.path}: served without the rights check")
    missing = sorted(f"{m} {p}" for m, p in (set(rules) | public) - served)
    if missing:
        raise UndeclaredRoute(f"in the role matrix but not served: {', '.join(missing)}")
