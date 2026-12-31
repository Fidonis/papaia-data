"""Routes of Data's interface (oberflaeche 2.3, 6.2; d&a 1.16).

Pages, each behind the rule of its route in `papaia_data.authz`:

- `/` overview, `/catalog` metric catalog, `/help` help with the kit glossary
  (every Data role). The overview lists the datasets and metrics, which every
  Data role may read, and the caller's own analyses, as the API does
  (`GET /api/v1/{datasets,metrics,analyses}`);
- `/reviews` review tasks (`data-reviewer`, `data-admin`); `/review` moves
  there with `308`;
- `/admin/integrations`, `/admin/settings` administration (`data-admin`). The
  audit log is a row into the manager, not a page of Data.

Routes the kit frame expects of every module:

- `/_kit/<kit version>/{css,js,icons,fonts}/<file>`: the kit's files from the
  vendored wheel, nothing else (no copy in this repository, DAT-28-A1);
- `/_kit/specimen`: the kit's reference content (`specimen_body`) in Data's
  frame, for every signed-in role, read by the kit's browser checks
  (interface spec 3.5, contract/specimen.md);
- `/_kit/brand/logo`: the installation's logo next to the catalog, only while
  its SHA-256 equals `branding.logo_sha256` and it is one of the raster
  formats the core writes (PNG, JPEG, WebP, at most 1 MiB);
- `POST /_kit/sidebar`: the sidebar cookie of this browser, with the form's
  CSRF token and one audit row (without the value);
- `POST /_kit/appearance`, `/_kit/language`: appearance and language are kept
  in the platform's settings and changed in My area (PLT-28); the forms lead
  there.

States (oberflaeche 2.4, `papaia_data.ui.states`), for a browser that asks for
HTML: a session without the role gets "Kein Zugang" (403) and an unknown
address "Nicht gefunden oder nicht erlaubt" (404), both in the frame; a
signed-out browser signs in and comes back to the address it asked for; a
refused frame form shows its message after pattern 8. Clients and bearer
requests get the `error.v1` envelope.
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import mimetypes
from collections.abc import Mapping
from typing import Any, Final
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import papaia_kit
from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from markupsafe import Markup
from papaia_kit import ui_dist_dir
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.correlation import accept_correlation_id
from papaia_kit.errors import CONTENT_TYPE, ErrorEnvelope, build_envelope
from papaia_kit.ui.glossary import load_glossary
from papaia_kit.ui.specimen import TEXTS as SPECIMEN_TEXTS
from papaia_kit.ui.specimen import specimen_body
from starlette.exceptions import HTTPException

from papaia_data.authz import Access, AccessDenied, Caller, denial_response, wants_html
from papaia_data.definitions.model import DRAFT, OUTDATED, REVIEWED, WITHDRAWN, Version
from papaia_data.definitions.store import Store
from papaia_data.identity import SESSION_COOKIE
from papaia_data.identity.signin import safe_next
from papaia_data.ui import csrf_token, states
from papaia_data.ui.shell import (
    LANGUAGE_SETTINGS,
    NAVIGATION,
    SIDEBAR_COOKIE,
    SIDEBARS,
    UiContext,
    display,
    page,
    visible,
)
from papaia_data.ui.templating import render
from papaia_data.ui.texts import load_catalog, text

KIT_VERSION: Final = papaia_kit.__version__
# Folders of the kit's dist directory a page loads, and the file types in each.
ASSETS: Final = {"css": {".css"}, "js": {".js"}, "icons": {".svg"}, "fonts": {".woff2"}}
TYPES: Final = {
    ".css": "text/css",
    ".js": "text/javascript",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
}
# The core's limit for platform/brand-logo (`papaia-ctl`, branding.logo).
MAX_LOGO_BYTES: Final = 1024 * 1024
MAX_FORM_BYTES: Final = 2048
SIDEBAR_MAX_AGE: Final = 365 * 24 * 3600
APPEARANCES: Final = ("light", "dark")
# Terms of the help page, in this order, from the kit glossary only (PLT-80).
HELP_TERMS: Final = (
    "datensatz",
    "kennzahl",
    "kennzahlenkatalog",
    "auswertung",
    "nachweis",
    "anbindung",
    "freischalten",
    "pruefen",
    "audit_log",
)
_NO_STORE: Final = {"Cache-Control": "no-store"}
_REVIEW_KEY: Final = {REVIEWED: "reviewed", DRAFT: "draft", OUTDATED: "outdated"}
_LOGO_POLICY: Final = "default-src 'none'; style-src 'unsafe-inline'"


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme == "https" and parts.netloc else None


def _policy(ui: UiContext) -> str:
    """Content policy of a page: own files only, no inline script or style."""
    targets = ["'self'"]
    catalog = ui.current_catalog()
    me = catalog.surface("me") if catalog is not None else None
    for url in (ui.issuer, me.public_url if me else ""):
        origin = _origin(url)
        if origin and origin not in targets:
            targets.append(origin)
    return (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        f"font-src 'self'; connect-src 'self'; form-action {' '.join(targets)}; "
        "frame-ancestors 'none'; base-uri 'none'"
    )


def _html(
    request: Request, ui: UiContext, caller: Caller, document: str, status: int = 200
) -> HTMLResponse:
    return HTMLResponse(
        document,
        status_code=status,
        headers={
            **_NO_STORE,
            "Content-Security-Policy": _policy(ui),
            "X-Content-Type-Options": "nosniff",
            # Same origin only: the frame's forms return to the page they came from.
            "Referrer-Policy": "same-origin",
            CORRELATION_HEADER: caller.correlation_id,
        },
    )


def _session_key(request: Request) -> str | None:
    """The cookie of a request that acts by its session (no bearer token)."""
    if request.headers.get("authorization") is not None:
        return None
    return request.cookies.get(SESSION_COOKIE)


def _envelope(envelope: ErrorEnvelope) -> JSONResponse:
    return JSONResponse(
        envelope.to_dict(),
        status_code=envelope.status,
        headers={**_NO_STORE, CORRELATION_HEADER: envelope.correlation_id},
        media_type=CONTENT_TYPE,
    )


def _current(request: Request) -> str:
    """The request path as the frame's current address: percent-encoded, an own path."""
    path = quote(request.url.path, safe="/")[:2048]
    return path if path.startswith("/") and not path.startswith("//") else "/"


def _browser(request: Request) -> bool:
    """A page load of a browser: `GET`, HTML wanted, no bearer token."""
    return (
        request.method == "GET"
        and request.headers.get("authorization") is None
        and wants_html(request)
    )


async def _read_form(request: Request) -> dict[str, str] | None:
    """The fields of a small url-encoded form; None for any other body."""
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media != "application/x-www-form-urlencoded":
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM_BYTES:
            return None
    try:
        pairs = parse_qsl(body.decode("ascii"), keep_blank_values=True, max_num_fields=4)
    except (UnicodeDecodeError, ValueError):
        return None
    fields = dict(pairs)
    return fields if len(fields) == len(pairs) else None


async def _choice(
    request: Request, caller: Caller, name: str, allowed: tuple[str, ...]
) -> str | None:
    """The one allowed value of form field `name`, after the CSRF check of a session."""
    fields = await _read_form(request)
    if fields is None or not set(fields) <= {"pk_csrf", name}:
        return None
    key = _session_key(request)
    if key is not None:
        sent = fields.get("pk_csrf", "")
        if not hmac.compare_digest(sent.encode(), csrf_token(key).encode()):
            return None
    value = fields.get(name)
    return value if value in allowed else None


def _back(request: Request, ui: UiContext) -> str:
    """The page the form came from, if it is a page of Data; else the overview."""
    own = urlsplit(ui.public_url)
    parts = urlsplit(request.headers.get("referer", "")[:2048])
    if (parts.scheme, parts.netloc) != (own.scheme, own.netloc):
        return "/"
    return safe_next(parts.path + (f"?{parts.query}" if parts.query else ""))


def _asset_response(version: str, folder: str, name: str) -> Response:
    suffixes = ASSETS.get(folder)
    if version != KIT_VERSION or suffixes is None:
        return Response(status_code=404)
    if (
        "/" in name
        or "\\" in name
        or name.startswith(".")
        or "." + name.rsplit(".", 1)[-1] not in suffixes
    ):
        return Response(status_code=404)
    path = ui_dist_dir() / folder / name
    if not path.is_file():
        return Response(status_code=404)
    media = (
        TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    )
    # The path names the kit version: the bytes never change under it.
    return Response(
        path.read_bytes(),
        media_type=media,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _logo_type(data: bytes) -> str | None:
    """Media type of a logo by its first bytes, as the core accepts it; None for any other.

    Raster formats only, as the core writes them: an SVG could carry script.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _logo_response(ui: UiContext) -> Response:
    catalog = ui.current_catalog()
    branding = catalog.branding if catalog is not None else None
    digest = str((branding or {}).get("logo_sha256") or "").removeprefix("sha256:")
    folder = ui.platform_dir
    if not digest or folder is None:
        return Response(status_code=404)
    try:
        with (folder / "brand-logo").open("rb") as handle:
            data = handle.read(MAX_LOGO_BYTES + 1)
    except OSError:
        return Response(status_code=404)
    media = _logo_type(data)
    if len(data) > MAX_LOGO_BYTES or media is None or hashlib.sha256(data).hexdigest() != digest:
        return Response(status_code=404)
    # A logo is shown, never run: the policy allows nothing beyond the image.
    return Response(
        data,
        media_type=media,
        headers={"Content-Security-Policy": _LOGO_POLICY, "X-Content-Type-Options": "nosniff"},
    )


def _content(name: str, **values: Any) -> Markup:
    return render(name, **values)


def _card(kind: str, version: Version, caller: Caller, t: Mapping[str, str]) -> dict[str, Any]:
    """One card of the overview: title, review state of a metric, responsible person."""
    own = version.responsible_sub == caller.sub
    person = t["overview.you"] if own else version.responsible_sub
    status = _REVIEW_KEY.get(version.status) if kind == "metric" else None
    return {
        "id": f"ov-{kind}-{version.id}",
        "title": version.content["title"],
        "description": version.content.get("description") or None,
        "status": status,
        "status_text": t[f"dialog.metric.status.{status}"] if status else None,
        "meta": None,
        "foot": t["overview.responsible"].format(person=person),
    }


async def _blocks(store: Store, caller: Caller, t: Mapping[str, str]) -> list[dict[str, Any]]:
    """Datasets, metrics (without withdrawn ones) and the caller's own analyses, by title."""
    datasets = await store.latest("dataset")
    metrics = [m for m in await store.latest("metric") if m.status != WITHDRAWN]
    analyses = await store.latest("analysis", responsible=caller.sub)
    titles = {d.id: d.content["title"] for d in datasets}
    blocks = []
    for name, kind, found in (
        ("datasets", "dataset", datasets),
        ("metrics", "metric", metrics),
        ("analyses", "analysis", analyses),
    ):
        cards = []
        for version in sorted(found, key=lambda v: (v.content["title"].casefold(), v.id)):
            card = _card(kind, version, caller, t)
            if kind == "metric":
                title = titles.get(version.content["dataset"]["id"])
                card["meta"] = f"{t['dialog.dataset.label']}: {title}" if title else None
            cards.append(card)
        action = {"label": t["nav.ask"], "href": "/ask"} if kind == "analysis" else None
        blocks.append({"name": name, "cards": cards, "action": action})
    return blocks


class Pages:
    """Pages in the frame: content pages, empty states, state pages and messages."""

    def __init__(self, access: Access, ui: UiContext) -> None:
        self.access = access
        self.ui = ui

    def show(
        self,
        request: Request,
        caller: Caller,
        *,
        path: str,
        title: str,
        content: Markup,
        status: int = 200,
    ) -> HTMLResponse:
        key = _session_key(request)
        document = page(
            request,
            self.ui,
            caller,
            path=path,
            title=title,
            content=content,
            csrf=csrf_token(key) if key else None,
        )
        return _html(request, self.ui, caller, document, status)

    def titled(
        self, request: Request, caller: Caller, path: str, name: str, content: Markup
    ) -> Response:
        """A page of Data under its title `page.<name>.title`."""
        title = text(display(request).lang, f"page.{name}.title")
        return self.show(request, caller, path=path, title=title, content=content)

    def empty(self, request: Request, caller: Caller, path: str, name: str) -> Response:
        """A page without content yet: what appears here, after pattern 6."""
        sentence = text(display(request).lang, f"page.{name}.text")
        return self.titled(request, caller, path, name, _content("empty", sentence=sentence))

    def state(self, request: Request, caller: Caller, shown: states.State, status: int) -> Response:
        path = _current(request)
        return self.show(
            request, caller, path=path, title=shown.title, content=shown.content, status=status
        )

    def invalid(self, request: Request, caller: Caller) -> Response:
        """A refused frame form: pattern 8 in the frame for a browser, else the envelope."""
        code = "PK-INPUT-001"
        envelope = build_envelope(code, correlation_id=caller.correlation_id)
        if not wants_html(request) or request.headers.get("authorization") is not None:
            return _envelope(envelope)
        lang = display(request).lang
        shown = states.error(lang, code, envelope.correlation_id, self.ui.current_catalog())
        return self.state(request, caller, shown, envelope.status)

    async def denied(self, request: Request, exc: Exception) -> Response:
        """403 of a session as "Kein Zugang" in the frame; everything else as before."""
        if not isinstance(exc, AccessDenied):
            raise exc
        forbidden = exc.envelope.status == 403  # noqa: PLR2004 - HTTP status
        person = self.access.signed_in(request) if forbidden else None
        if person is None or not wants_html(request):
            return denial_response(request, exc)
        cid = exc.envelope.correlation_id
        shown = states.no_access(display(request).lang, self.ui.current_catalog(), cid)
        return self.state(request, dataclasses.replace(person, correlation_id=cid), shown, 403)

    async def not_found(self, request: Request, exc: Exception) -> Response:
        """An unknown address: the page in the frame, the sign-in, or the envelope."""
        if not isinstance(exc, HTTPException):
            raise exc
        if exc.status_code != 404:  # noqa: PLR2004 - HTTP status
            return await http_exception_handler(request, exc)
        cid = accept_correlation_id(request.headers.get(CORRELATION_HEADER))
        if not _browser(request):
            return _envelope(build_envelope("PK-ACCESS-001", correlation_id=cid))
        person = self.access.signed_in(request)
        if person is None:
            # Sign in first; afterwards exactly this address (PLT-59-A4).
            path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            query = urlencode({"next": safe_next(path)})
            headers = {**_NO_STORE, CORRELATION_HEADER: cid}
            return RedirectResponse(f"/auth/login?{query}", status_code=303, headers=headers)
        shown = states.not_found(display(request).lang, cid)
        return self.state(request, dataclasses.replace(person, correlation_id=cid), shown, 404)


def register(app: FastAPI, access: Access, ui: UiContext, store: Store) -> None:
    """Add the routes to the application itself, so `check_routes` sees each one."""
    guard = {
        operation: access.guard(operation)
        for operation in (
            "view_overview",
            "view_catalog",
            "view_reviews",
            "view_admin_integrations",
            "view_admin_settings",
            "view_help",
            "view_specimen",
            "set_sidebar",
            "open_appearance",
            "open_language",
        )
    }

    pages = Pages(access, ui)
    app.add_exception_handler(AccessDenied, pages.denied)
    app.add_exception_handler(HTTPException, pages.not_found)

    @app.get("/")
    async def overview(
        request: Request,
        caller: Caller = Depends(guard["view_overview"]),  # noqa: B008
    ) -> Response:
        lang = display(request).lang
        t = load_catalog(lang)
        places = [
            {"label": text(lang, key), "href": href}
            for group in NAVIGATION
            for key, href, _symbol in group.items
            if visible(href, caller.roles)
        ]
        blocks = await _blocks(store, caller, t)
        content = _content("overview", t=t, pk_lang=lang, places=places, blocks=blocks)
        return pages.titled(request, caller, "/", "overview", content)

    @app.get("/catalog")
    def catalog(
        request: Request,
        caller: Caller = Depends(guard["view_catalog"]),  # noqa: B008
    ) -> Response:
        return pages.empty(request, caller, "/catalog", "catalog")

    @app.get("/reviews")
    def reviews(
        request: Request,
        caller: Caller = Depends(guard["view_reviews"]),  # noqa: B008
    ) -> Response:
        return pages.empty(request, caller, "/reviews", "reviews")

    @app.get("/admin/integrations")
    def integrations(
        request: Request,
        caller: Caller = Depends(guard["view_admin_integrations"]),  # noqa: B008
    ) -> Response:
        return pages.empty(request, caller, "/admin/integrations", "integrations")

    @app.get("/admin/settings")
    def settings(
        request: Request,
        caller: Caller = Depends(guard["view_admin_settings"]),  # noqa: B008
    ) -> Response:
        return pages.empty(request, caller, "/admin/settings", "settings")

    @app.get("/help")
    def help_page(
        request: Request,
        caller: Caller = Depends(guard["view_help"]),  # noqa: B008
    ) -> Response:
        lang = display(request).lang
        glossary = load_glossary()
        terms = [
            (part.term, part.definition)
            for part in (glossary.by_id[entry].lang(lang) for entry in HELP_TERMS)
        ]
        content = _content("help", t=load_catalog(lang), pk_lang=lang, terms=terms)
        return pages.titled(request, caller, "/help", "help", content)

    @app.get("/_kit/specimen")
    def specimen(
        request: Request,
        caller: Caller = Depends(guard["view_specimen"]),  # noqa: B008
    ) -> Response:
        lang = display(request).lang
        # The kit names its reference page itself, in the page language.
        title = SPECIMEN_TEXTS[lang]["title"]
        return pages.show(
            request, caller, path="/_kit/specimen", title=title, content=specimen_body(lang)
        )

    @app.get("/review")
    def review_moved() -> Response:
        return RedirectResponse("/reviews", status_code=308)

    @app.get("/_kit/brand/logo")
    def brand_logo() -> Response:
        return _logo_response(ui)

    @app.get("/_kit/{version}/{folder}/{name}")
    def kit_asset(version: str, folder: str, name: str) -> Response:
        return _asset_response(version, folder, name)

    @app.post("/_kit/sidebar")
    async def sidebar(
        request: Request,
        caller: Caller = Depends(guard["set_sidebar"]),  # noqa: B008
    ) -> Response:
        value = await _choice(request, caller, "sidebar", SIDEBARS)
        if value is None:
            return pages.invalid(request, caller)
        await access.record(caller, "set_sidebar")
        response = RedirectResponse(_back(request, ui), status_code=303, headers=_NO_STORE)
        response.set_cookie(
            SIDEBAR_COOKIE,
            value,
            max_age=SIDEBAR_MAX_AGE,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    async def to_my_area(
        request: Request, caller: Caller, name: str, allowed: tuple[str, ...]
    ) -> Response:
        if await _choice(request, caller, name, allowed) is None:
            return pages.invalid(request, caller)
        catalog = ui.current_catalog()
        me = catalog.surface("me") if catalog is not None else None
        return RedirectResponse(me.public_url if me else "/", status_code=303, headers=_NO_STORE)

    @app.post("/_kit/appearance")
    async def appearance(
        request: Request,
        caller: Caller = Depends(guard["open_appearance"]),  # noqa: B008
    ) -> Response:
        return await to_my_area(request, caller, "appearance", APPEARANCES)

    @app.post("/_kit/language")
    async def language(
        request: Request,
        caller: Caller = Depends(guard["open_language"]),  # noqa: B008
    ) -> Response:
        return await to_my_area(request, caller, "language", LANGUAGE_SETTINGS)
