"""The kit's frame around every page of Data (oberflaeche 2.1-2.3, 3.4, 6.2; RE-76, RE-78).

Data renders no frame of its own: a page is the content of `main` inside
`papaia_kit.ui.render_shell()`, with the input checked by
`parse_shell_input()` (schema, own links, catalog reader). Module names,
symbols and the switcher come from the platform catalog, the fixed frame
texts, stylesheet, script and fonts from the kit, so Data reads and looks like
the manager (DAT-28-A1).

The navigation is display only. Which groups a person sees is derived from the
same rules `papaia_data.authz` enforces on every request, so a hidden entry is
also a refused address (DAT-28-A5), never the other way round.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from fastapi import Request
from markupsafe import Markup
from papaia_kit.catalog import Catalog, ServicesReader
from papaia_kit.ui import ShellInputError, parse_shell_input, render_shell
from papaia_kit.ui.glossary import load_glossary
from papaia_kit.ui.shell import INPUT_FORMAT

from papaia_data import __version__
from papaia_data.authz import RULES, Caller
from papaia_data.ui.texts import LANGUAGES, browser_language, text

log = logging.getLogger("papaia_data.ui")

MODULE_ID: Final = "data"
ICON: Final = "data"
FALLBACK_INSTALLATION: Final = "papaia"
UI_COOKIE: Final = "pk_ui"
SIDEBAR_COOKIE: Final = "pk_sidebar"
THEMES: Final = ("light", "dark", "system")
SIDEBARS: Final = ("pinned", "collapsed")
LANGUAGE_SETTINGS: Final = ("browser", *LANGUAGES)
# Target of the row "Audit-Log (in Manager)": the manager's audit page,
# filtered to Data's writer (oberflaeche 7, UXB-S06). Data has no page for it.
MANAGER_AUDIT: Final = "audit?target=papaia-data"
MAX_LABEL: Final = 200
_UI_VALUE = re.compile(r"(light|dark|system)\.(browser|de|en)\.[A-Za-z0-9_-]{1,128}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


@dataclass(frozen=True)
class UiContext:
    """What the pages need besides the request: own address and the platform catalog."""

    public_url: str
    # Issuer of the sign-in: the sign-out form ends there (content policy).
    issuer: str = ""
    catalog: ServicesReader | None = None
    installation: str = FALLBACK_INSTALLATION

    def current_catalog(self) -> Catalog | None:
        return self.catalog.get() if self.catalog is not None else None

    @property
    def platform_dir(self) -> Path | None:
        """The folder of the catalog (the logo lies next to it)."""
        return self.catalog.path.parent if self.catalog is not None else None


@dataclass(frozen=True)
class Display:
    """Language, appearance and sidebar of one page."""

    lang: str
    language_setting: str
    theme: str
    sidebar: str


@dataclass(frozen=True)
class _Group:
    key: str
    # Text key, address and row symbol of each entry (shell contract, section 15).
    items: tuple[tuple[str, str, str], ...]


# Navigation of Data after the kit's fixed first entry "Übersicht" (oberflaeche
# 6.2). The roles of each entry are those of its route in `authz.RULES`.
NAVIGATION: Final = (
    _Group(
        "nav.group.ask",
        (
            ("nav.ask", "/ask", "message-square-plus"),
            ("nav.projects", "/projects", "folder"),
        ),
    ),
    _Group("nav.group.catalog", (("nav.catalog", "/catalog", "chart-column"),)),
    _Group("nav.group.reviews", (("nav.reviews", "/reviews", "circle-check"),)),
    _Group(
        "nav.group.admin",
        (
            ("nav.admin.integrations", "/admin/integrations", "plug"),
            ("nav.admin.settings", "/admin/settings", "settings"),
        ),
    ),
)
# Symbol of the row into the manager's audit log.
AUDIT_SYMBOL: Final = "history"
_GET_ROLES: Final = {rule.path: rule.roles for rule in RULES if rule.method == "GET"}


def display(request: Request) -> Display:
    """Display values of the request: shared cookie `pk_ui`, `pk_sidebar`, `Accept-Language`.

    `pk_ui` is `<appearance>.<locale>.<etag>`, set by the module that wrote the
    person's settings (oberflaeche 3.3); anything else is ignored.
    """
    theme, setting = "system", "browser"
    shared = request.cookies.get(UI_COOKIE)
    if shared and (match := _UI_VALUE.fullmatch(shared)):
        theme, setting = match.group(1), match.group(2)
    lang = (
        setting
        if setting in LANGUAGES
        else browser_language(request.headers.get("accept-language"))
    )
    sidebar = request.cookies.get(SIDEBAR_COOKIE)
    return Display(lang, setting, theme, sidebar if sidebar in SIDEBARS else "pinned")


def visible(path: str, roles: frozenset[str]) -> bool:
    """Whether the person may open the page at `path` (the rule of its route)."""
    return bool(_GET_ROLES.get(path, frozenset()) & roles)


def _label(value: object, fallback: str) -> str:
    cleaned = _CONTROL.sub(" ", str(value or "")).strip()[:MAX_LABEL].strip()
    return cleaned or fallback


def navigation(
    lang: str, roles: frozenset[str], current: str, catalog: Catalog | None
) -> dict[str, Any]:
    groups: list[dict[str, Any]] = []
    for group in NAVIGATION:
        items: list[dict[str, str]] = [
            {"label": text(lang, key), "href": href, "symbol": symbol}
            for key, href, symbol in group.items
            if visible(href, roles)
        ]
        manager = catalog.surface("manager") if catalog is not None else None
        if group.key == "nav.group.admin" and items and manager is not None:
            base = (
                manager.public_url if manager.public_url.endswith("/") else manager.public_url + "/"
            )
            items.append(
                {
                    "label": text(lang, "nav.admin.audit"),
                    "href": base + MANAGER_AUDIT,
                    "module": "manager",
                    "symbol": AUDIT_SYMBOL,
                }
            )
        if items:
            groups.append({"label": text(lang, group.key), "items": items})
    return {"current": current, "groups": groups}


def own_module() -> dict[str, Any]:
    """Data as the frame names it; the display name is the glossary's (E-14), the
    version stands in the frame's version line."""
    titles = load_glossary().fixed.modules[MODULE_ID]
    return {
        "id": MODULE_ID,
        "title": {"de": titles["de"], "en": titles["en"]},
        "icon": ICON,
        "version": __version__,
    }


def _plain(value: Any) -> Any:
    """A catalog read by the kit (read-only mappings, tuples) as plain JSON data."""
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def shell_input(
    *,
    ui: UiContext,
    shown: Display,
    person: str,
    roles: Sequence[str],
    csrf: str,
    path: str,
    title: str,
) -> dict[str, Any]:
    """A `papaia.shell-input/1` document for one page of Data."""
    catalog = ui.current_catalog()
    doc: dict[str, Any] = {
        "format": INPUT_FORMAT,
        "module": own_module(),
        "catalog": _plain(catalog.data) if catalog is not None else None,
        "person": {"display_name": person, "roles": list(roles)},
        "locale": shown.lang,
        "language_setting": shown.language_setting,
        "theme": shown.theme,
        "sidebar": shown.sidebar,
        "csrf_token": csrf,
        "page": {"title": title},
        "nav": navigation(shown.lang, frozenset(roles), path, catalog),
    }
    if catalog is None or catalog.branding is None:
        doc["branding"] = {"name": ui.installation}
    return doc


def _without_catalog(doc: dict[str, Any], installation: str) -> dict[str, Any]:
    nav = dict(doc["nav"])
    nav["groups"] = [
        {**g, "items": [i for i in g["items"] if "module" not in i]} for g in nav["groups"]
    ]
    nav["groups"] = [g for g in nav["groups"] if g["items"]]
    return {**doc, "catalog": None, "branding": {"name": installation}, "nav": nav}


def page(
    request: Request,
    ui: UiContext,
    caller: Caller,
    *,
    path: str,
    title: str,
    content: Markup,
    csrf: str | None,
) -> str:
    """The HTML document of one page: the kit frame with `content` in `main` under `title`."""
    shown = display(request)
    doc = shell_input(
        ui=ui,
        shown=shown,
        person=_label(caller.display_name, caller.sub),
        roles=sorted(caller.roles),
        csrf=csrf or secrets.token_urlsafe(32),
        path=path,
        title=title,
    )
    try:
        checked = parse_shell_input(doc)
    except ShellInputError as exc:
        if doc["catalog"] is None:
            raise
        # A catalog the frame refuses is left out, never half used.
        log.warning("shell input refused with the catalog: %s", "; ".join(exc.problems[:5]))
        checked = parse_shell_input(_without_catalog(doc, ui.installation))
    return render_shell(checked, content)
