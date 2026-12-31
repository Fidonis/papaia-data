"""Data's interface in the kit frame: shell, navigation, terms (DAT-28, PLT-24, PLT-25, PLT-27).

Every page of `papaia_data.ui` is the content of `main` inside the kit's shell
(`papaia_kit.ui.render_shell`); stylesheet, script, symbols and fonts are the
kit's files of the vendored version. The navigation follows the roles of the
session, and every page is checked on the server as well: "Prüfen" and
"Verwaltung" stay hidden from a member and their addresses answer 403
(DAT-28-A5). The texts come from the catalogs in `papaia_data/ui/i18n`, which
the kit's word check reads with zero findings (DAT-28-A3).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

import papaia_kit
import pytest
from fastapi.testclient import TestClient
from identity_double import PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from papaia_kit import contract_dir, ui_dist_dir
from papaia_kit.catalog import Catalog, ServicesReader
from papaia_kit.ui.glossary import load_glossary
from papaia_kit.ui.words import check_module

import papaia_data
from papaia_data.app import Services, create_app
from papaia_data.health import HealthMonitor
from papaia_data.identity import SESSION_COOKIE
from papaia_data.ui import csrf_token
from papaia_data.ui.texts import CATALOG_DIR, MAP_FILE, load_catalog

ROOT = Path(__file__).resolve().parents[3]
KIT_VERSION = papaia_kit.__version__
HTML = {"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"}
MEMBER, REVIEWER, ADMIN = ["data-member"], ["data-reviewer"], ["data-admin"]
PAGES = ("/", "/catalog", "/reviews", "/admin/integrations", "/admin/settings", "/help")


def _reference_catalog() -> dict[str, Any]:
    raw = (contract_dir() / "shell" / "inputs" / "rs-anna-de-light.json").read_text("utf-8")
    catalog: dict[str, Any] = json.loads(raw)["catalog"]
    return catalog


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def platform(tmp_path: Path) -> Path:
    folder = tmp_path / "platform"
    folder.mkdir()
    (folder / "services.json").write_text(json.dumps(_reference_catalog()), "utf-8")
    return folder


@pytest.fixture
def services(
    issuer: FakeIssuer, clock: FakeClock, rows: list[dict[str, Any]], platform: Path
) -> Services:
    async def up() -> bool:
        return True

    return wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        audit=rows.append,
        catalog_file=platform / "services.json",
    )


@pytest.fixture
def client(services: Services) -> TestClient:
    return TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)


def _signed_in(client: TestClient, issuer: FakeIssuer, roles: list[str]) -> TestClient:
    issuer.person_roles = roles
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    assert client.get("/auth/callback", params=answer).status_code == 303
    return client


def _csrf(client: TestClient) -> str:
    key = client.cookies.get(SESSION_COOKIE)
    assert key
    return csrf_token(key)


def _nav(page: str) -> str:
    match = re.search(r'<nav class="pk-nav".*?</nav>', page, re.S)
    assert match, "no navigation zone"
    return match.group(0)


def _main(page: str) -> str:
    match = re.search(r'<main id="pk-main"[^>]*>(.*?)</main>', page, re.S)
    assert match, "no main landmark"
    return match.group(1)


# --- the frame (DAT-28-A1, PLT-24-A2, PLT-25) ---------------------------------


def test_overview_is_rendered_in_the_kit_shell(client: TestClient, issuer: FakeIssuer) -> None:
    _signed_in(client, issuer, MEMBER)
    response = client.get("/", headers=HTML)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    assert f'<meta name="papaia-kit" content="{KIT_VERSION}">' in page
    assert f'href="/_kit/{KIT_VERSION}/css/papaia-kit.css"' in page
    assert f'src="/_kit/{KIT_VERSION}/js/shell.js"' in page
    for zone in ("brand", "switcher", "nav", "footer", "page-header"):
        assert f'data-pk-zone="{zone}"' in page, zone
    assert page.count("<h1>") == 1
    assert '<a class="pk-skip" href="#pk-main">' in page
    assert "<title>Übersicht – Data – Musterfirma</title>" in page
    # The account menu names the person from the ID token.
    assert "Kontomenü für Anna Beispiel" in page


def test_pages_send_a_strict_content_security_policy(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, ADMIN)
    response = client.get("/", headers=HTML)
    policy = response.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert "script-src 'self'" in policy and "style-src 'self'" in policy
    assert "unsafe-inline" not in policy and "unsafe-eval" not in policy
    assert "frame-ancestors 'none'" in policy
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert "<script>" not in response.text and " style=" not in response.text


def test_the_switcher_comes_from_the_catalog(client: TestClient, issuer: FakeIssuer) -> None:
    _signed_in(client, issuer, MEMBER)
    page = client.get("/", headers=HTML).text
    switcher = re.search(r'<details class="pk-switcher".*?</details>', page, re.S)
    assert switcher
    assert 'href="https://data.example.test/" aria-current="page"' in switcher.group(0)
    # Only modules the person may open; Studio needs a Studio role.
    assert "https://studio.example.test/" not in switcher.group(0)
    assert "https://me.example.test/" in switcher.group(0)
    # Brand leads to Data's own overview; its name starts with its visible text.
    brand = 'aria-label="Musterfirma Testinstallation, Übersicht"'
    assert f'<a href="/" {brand}>' in page


def test_every_navigation_row_has_a_symbol_and_the_footer_names_data_s_version(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, [*MEMBER, *REVIEWER, *ADMIN])
    page = client.get("/", headers=HTML).text
    nav = re.search(r'<nav class="pk-nav".*?</nav>', page, re.S)
    assert nav
    # A row without a symbol of the sprite would carry the first letter instead.
    assert "pk-nav-mark" not in nav.group(0)
    rows = re.findall(r"data-pk-nav-symbol", nav.group(0))
    assert len(rows) == len(re.findall(r"<li", nav.group(0)))
    version = re.search(r'<p class="pk-version">(.*?)</p>', page, re.S)
    assert version
    assert f"Data {papaia_data.__version__}" in version.group(1)


def test_without_a_catalog_the_frame_names_the_module_itself(
    issuer: FakeIssuer, clock: FakeClock, tmp_path: Path
) -> None:
    async def up() -> bool:
        return True

    services = wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        catalog_file=tmp_path / "absent" / "services.json",
    )
    client = _signed_in(
        TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False), issuer, MEMBER
    )
    page = client.get("/", headers=HTML).text
    assert '<div class="pk-switcher" data-pk-zone="switcher">' in page
    assert "<title>Übersicht – Data – papaia</title>" in page
    assert '<a href="/" aria-label="papaia, Übersicht">' in page


def test_kit_files_are_served_from_the_vendored_kit(client: TestClient) -> None:
    for folder, name, media in (
        ("css", "papaia-kit.css", "text/css"),
        ("js", "shell.js", "text/javascript"),
        ("icons", "sprite.svg", "image/svg+xml"),
        ("fonts", "manrope-latin-700-normal.woff2", "font/woff2"),
    ):
        response = client.get(f"/_kit/{KIT_VERSION}/{folder}/{name}")
        assert response.status_code == 200, name
        assert response.headers["content-type"].startswith(media)
        assert response.content == (ui_dist_dir() / folder / name).read_bytes()
        assert "immutable" in response.headers["cache-control"]


@pytest.mark.parametrize(
    "path",
    [
        "/_kit/0.0.1/css/papaia-kit.css",
        f"/_kit/{KIT_VERSION}/tailwind/preset.cjs",
        f"/_kit/{KIT_VERSION}/css/missing.css",
        f"/_kit/{KIT_VERSION}/css/..%2Fjs%2Fshell.js",
        f"/_kit/{KIT_VERSION}/css/.hidden.css",
        f"/_kit/{KIT_VERSION}/fonts/LICENSE-OFL-1.1-Manrope.txt",
    ],
)
def test_only_kit_files_of_the_pinned_version_are_served(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_the_repository_keeps_no_copy_of_the_design_files() -> None:
    """DAT-28-A1: Data binds the shared package and has no stylesheet, font or token file."""
    own = [
        p
        for p in (ROOT / "apps").rglob("*")
        if p.suffix in {".css", ".woff", ".woff2", ".ttf", ".scss"}
        or p.name.endswith("tokens.json")
    ]
    assert own == []
    kit_files = {
        hashlib.sha256(p.read_bytes()).hexdigest() for p in ui_dist_dir().rglob("*") if p.is_file()
    }
    ours = {
        hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ROOT / "apps" / "data" / "src").rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }
    assert kit_files.isdisjoint(ours)


PNG = b"\x89PNG\r\n\x1a\n"
MIB = 1024 * 1024


def _branded_client(
    issuer: FakeIssuer, clock: FakeClock, folder: Path, logo: bytes, *, digest: str | None = None
) -> TestClient:
    """A client whose catalog pins `digest` (default: the logo's) with `logo` next to it."""
    folder.mkdir()
    catalog = _reference_catalog()
    catalog["branding"]["logo_sha256"] = digest or hashlib.sha256(logo).hexdigest()
    (folder / "services.json").write_text(json.dumps(catalog), "utf-8")
    (folder / "brand-logo").write_bytes(logo)

    async def up() -> bool:
        return True

    services = wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        catalog_file=folder / "services.json",
    )
    return TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)


def test_the_logo_is_served_only_with_the_pinned_digest(
    issuer: FakeIssuer, clock: FakeClock, tmp_path: Path
) -> None:
    logo = PNG + b"\x00" * 64
    client = _branded_client(issuer, clock, tmp_path / "platform", logo)
    response = client.get("/_kit/brand/logo")
    assert response.status_code == 200
    assert response.content == logo
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-security-policy"].startswith("default-src 'none'")
    assert response.headers["x-content-type-options"] == "nosniff"
    (tmp_path / "platform" / "brand-logo").write_bytes(logo + b"\x00")
    assert client.get("/_kit/brand/logo").status_code == 404


def test_without_a_logo_file_the_logo_answers_404(client: TestClient) -> None:
    assert client.get("/_kit/brand/logo").status_code == 404


@pytest.mark.parametrize(
    ("logo", "media"),
    [
        (b"\xff\xd8\xff\xe0" + b"\x00" * 64, "image/jpeg"),
        (b"RIFF" + (72).to_bytes(4, "little") + b"WEBPVP8 " + b"\x00" * 64, "image/webp"),
        (PNG + b"\x00" * (MIB - len(PNG) - 1), "image/png"),
        (PNG + b"\x00" * (MIB - len(PNG)), "image/png"),
    ],
    ids=["jpeg", "webp", "png-just-under-1-mib", "png-exactly-1-mib"],
)
def test_the_core_logo_formats_are_served_with_their_media_type(
    issuer: FakeIssuer, clock: FakeClock, tmp_path: Path, logo: bytes, media: str
) -> None:
    # The core writes PNG, JPEG or WebP of at most 1 MiB into platform/brand-logo.
    client = _branded_client(issuer, clock, tmp_path / "platform", logo)
    response = client.get("/_kit/brand/logo")
    assert response.status_code == 200
    assert response.headers["content-type"] == media
    assert response.content == logo


@pytest.mark.parametrize(
    "logo",
    [
        (contract_dir() / "shell" / "inputs" / "branding" / "logo.svg").read_bytes(),
        b"GIF89a" + b"\x00" * 64,
        b"RIFF" + (72).to_bytes(4, "little") + b"WAVEfmt " + b"\x00" * 64,
        b"\x00" * 64,
        PNG + b"\x00" * MIB,
    ],
    ids=["svg", "gif", "riff-not-webp", "unknown", "png-over-1-mib"],
)
def test_a_logo_of_another_format_or_size_answers_404(
    issuer: FakeIssuer, clock: FakeClock, tmp_path: Path, logo: bytes
) -> None:
    client = _branded_client(issuer, clock, tmp_path / "platform", logo)
    assert client.get("/_kit/brand/logo").status_code == 404


# --- navigation by role (DAT-28-A5, RE-78) ------------------------------------


def test_member_sees_neither_review_nor_administration(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, MEMBER)
    nav = _nav(client.get("/", headers=HTML).text)
    assert ">Übersicht<" in nav
    assert ">Kennzahlenkatalog<" in nav
    assert "Prüfen" not in nav and "/reviews" not in nav
    assert "Verwaltung" not in nav and "/admin/" not in nav


@pytest.mark.parametrize("path", ["/reviews", "/admin/integrations", "/admin/settings"])
def test_member_gets_403_on_review_and_administration(
    client: TestClient, issuer: FakeIssuer, path: str, rows: list[dict[str, Any]]
) -> None:
    _signed_in(client, issuer, MEMBER)
    response = client.get(path, headers=HTML)
    assert response.status_code == 403
    assert "Kein Zugang" in response.text
    (row,) = rows
    assert (row["result"], row["sub"]) == ("denied", PERSON)


def test_reviewer_sees_the_review_group(client: TestClient, issuer: FakeIssuer) -> None:
    _signed_in(client, issuer, REVIEWER)
    page = client.get("/reviews", headers=HTML)
    assert page.status_code == 200
    nav = _nav(page.text)
    assert re.search(r'<h2 id="pk-nav-g\d+" class="pk-nav-group">Prüfen</h2>', nav)
    assert '<a href="/reviews" aria-current="page">' in nav
    assert "Verwaltung" not in nav
    assert client.get("/admin/settings", headers=HTML).status_code == 403


def test_administrator_sees_the_administration_group(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, ADMIN)
    nav = _nav(client.get("/admin/integrations", headers=HTML).text)
    group = nav.split('class="pk-nav-group">Verwaltung</h2>', 1)[1]
    labels = re.findall(r'<span class="pk-label">([^<]+)', group)
    assert [label.strip() for label in labels] == ["Anbindungen", "Einstellungen", "Audit-Log"]
    # The audit log is a row into the manager, not a page of Data.
    assert 'href="https://manager.example.test/audit?target=papaia-data"' in group
    assert '<span class="pk-in-module">(in Manager)</span>' in group
    assert client.get("/admin/audit", headers=HTML).status_code == 404
    assert client.get("/admin/settings", headers=HTML).status_code == 200


def test_without_the_manager_in_the_catalog_there_is_no_audit_row(
    issuer: FakeIssuer, clock: FakeClock, tmp_path: Path
) -> None:
    catalog = _reference_catalog()
    catalog["services"] = [s for s in catalog["services"] if s["id"] != "manager"]
    (tmp_path / "services.json").write_text(json.dumps(catalog), "utf-8")

    async def up() -> bool:
        return True

    services = wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        catalog_file=tmp_path / "services.json",
    )
    client = _signed_in(
        TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False), issuer, ADMIN
    )
    nav = _nav(client.get("/", headers=HTML).text)
    assert "Audit-Log" not in nav
    assert ">Anbindungen<" in nav


class _DriftedReader(ServicesReader):
    """A reader whose catalog the frame's own check refuses (a content hash that drifted)."""

    def get(self) -> Catalog | None:
        catalog = super().get()
        assert catalog is not None
        data = json.loads(self.path.read_text("utf-8"))
        data["services"][0]["ui"][0]["title"]["de"] = "Geändert"
        return dataclasses.replace(catalog, data=data)


def test_a_catalog_the_frame_refuses_is_left_out(
    issuer: FakeIssuer, clock: FakeClock, platform: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def up() -> bool:
        return True

    services = wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        catalog_file=platform / "services.json",
    )
    ui = dataclasses.replace(services.ui, catalog=_DriftedReader(platform / "services.json"))
    services = dataclasses.replace(services, ui=ui)
    client = _signed_in(
        TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False), issuer, ADMIN
    )
    with caplog.at_level(logging.WARNING, logger="papaia_data.ui"):
        page = client.get("/admin/settings", headers=HTML)
    assert page.status_code == 200
    # Never half used: no switcher, no row into the manager, the installation's own name.
    assert '<div class="pk-switcher" data-pk-zone="switcher">' in page.text
    assert '<details class="pk-switcher"' not in page.text
    nav = _nav(page.text)
    assert "Audit-Log" not in nav and "(in Manager)" not in nav
    assert ">Einstellungen<" in nav
    assert "manager.example.test" not in page.text
    (record,) = [r for r in caplog.records if r.name == "papaia_data.ui"]
    assert record.levelno == logging.WARNING
    assert "shell input refused with the catalog" in record.getMessage()
    assert "content_hash" in record.getMessage()


def test_old_review_address_moves_permanently(client: TestClient) -> None:
    response = client.get("/review")
    assert response.status_code == 308
    assert response.headers["location"] == "/reviews"


@pytest.mark.parametrize("path", PAGES)
def test_every_page_has_its_title_and_marks_its_navigation_entry(
    client: TestClient, issuer: FakeIssuer, path: str
) -> None:
    _signed_in(client, issuer, ["data-reviewer", "data-admin"])
    page = client.get(path, headers=HTML).text
    assert page.count("<h1>") == 1
    if path != "/help":
        assert f'<a href="{path}" aria-current="page">' in _nav(page)
    assert _main(page).strip()


# --- signed out and by bearer token -------------------------------------------


def test_a_browser_without_session_is_sent_to_sign_in(client: TestClient) -> None:
    response = client.get("/catalog", headers=HTML)
    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login?next=%2Fcatalog"


def test_a_client_without_session_gets_the_error_envelope(client: TestClient) -> None:
    response = client.get("/catalog")
    assert response.status_code == 401
    assert response.json()["code"] == "PK-AUTH-001"


def test_a_bearer_request_for_a_page_is_not_sent_to_sign_in(
    client: TestClient, issuer: FakeIssuer
) -> None:
    token = issuer.person_token(azp=STUDIO, aud="papaia-data", lifetime=-120, roles=MEMBER)
    response = client.get("/", headers={**HTML, "Authorization": f"Bearer {token}"})
    assert response.status_code == 401


# --- language, appearance, sidebar (PLT-28) -----------------------------------


def test_language_follows_the_browser_without_a_setting(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, MEMBER)
    page = client.get("/", headers={**HTML, "Accept-Language": "en-GB,en;q=0.9,de;q=0.5"}).text
    assert '<html lang="en">' in page
    assert ">Metric catalog<" in _nav(page)
    assert "<title>Overview – Data – Musterfirma</title>" in page


def test_the_shared_display_cookie_sets_language_and_appearance(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, MEMBER)
    client.cookies.set("pk_ui", "dark.en.W-1a2b")
    page = client.get("/", headers={**HTML, "Accept-Language": "de"}).text
    assert '<html lang="en" data-theme="dark">' in page
    client.cookies.set("pk_ui", "system.browser.W-1a2b")
    page = client.get("/", headers={**HTML, "Accept-Language": "de"}).text
    assert '<html lang="de">' in page


@pytest.mark.parametrize("value", ["dark", "dark.xx.1", "neon.de.1", "dark.de.\x01", "a" * 300])
def test_a_malformed_display_cookie_is_ignored(
    client: TestClient, issuer: FakeIssuer, value: str
) -> None:
    _signed_in(client, issuer, MEMBER)
    client.cookies.set("pk_ui", value)
    page = client.get("/", headers=HTML)
    assert page.status_code == 200
    assert '<html lang="de">' in page.text


def test_sidebar_form_sets_the_cookie_and_writes_one_audit_row(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    _signed_in(client, issuer, MEMBER)
    response = client.post(
        "/_kit/sidebar",
        data={"pk_csrf": _csrf(client), "sidebar": "collapsed"},
        headers={"Referer": f"{PUBLIC}/catalog"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/catalog"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("pk_sidebar=collapsed;")
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie
    (row,) = rows
    assert row["format"] == "papaia.audit/1"
    assert (row["result"], row["event"], row["operation"], row["effect"]) == (
        "allowed",
        "operation",
        "set_sidebar",
        "write",
    )
    assert row["sub"] == PERSON
    assert "collapsed" not in json.dumps(row)
    page = client.get("/", headers=HTML).text
    assert 'data-pk-sidebar="collapsed"' in page


def test_a_bearer_sidebar_write_is_audited_with_the_identity_of_the_token(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    token = issuer.person_token(azp=STUDIO, aud="papaia-data", roles=MEMBER)
    response = client.post(
        "/_kit/sidebar",
        data={"sidebar": "collapsed"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 303
    (row,) = rows
    assert (row["result"], row["operation"]) == ("allowed", "set_sidebar")
    # The row carries what the chain verified, not the values of a browser session.
    assert (row["identity_kind"], row["service_account"]) == ("person", None)
    assert (row["azp"], row["aud"]) == (STUDIO, "papaia-data")
    assert (row["origin_azp"], row["origin_source"]) == (STUDIO, "azp")


def test_a_session_sidebar_write_is_audited_as_the_person(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]]
) -> None:
    _signed_in(client, issuer, MEMBER)
    client.post("/_kit/sidebar", data={"pk_csrf": _csrf(client), "sidebar": "pinned"})
    (row,) = rows
    assert (row["identity_kind"], row["service_account"]) == ("person", None)
    assert (row["azp"], row["aud"], row["origin_azp"]) == ("papaia-data-ui", None, "papaia-data-ui")


@pytest.mark.parametrize(
    "form",
    [
        {"sidebar": "collapsed"},
        {"pk_csrf": "x" * 43, "sidebar": "collapsed"},
        {"pk_csrf": None, "sidebar": "wide"},
        {"pk_csrf": None, "sidebar": "collapsed", "extra": "1"},
        {"pk_csrf": None},
    ],
    ids=["no-token", "wrong-token", "unknown-value", "unknown-field", "no-value"],
)
def test_sidebar_form_refuses_bad_input(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]], form: dict[str, Any]
) -> None:
    _signed_in(client, issuer, MEMBER)
    data = {k: (_csrf(client) if v is None else v) for k, v in form.items()}
    response = client.post("/_kit/sidebar", data=data)
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"
    assert "set-cookie" not in response.headers
    assert rows == []


def test_a_foreign_referer_returns_to_the_overview(client: TestClient, issuer: FakeIssuer) -> None:
    _signed_in(client, issuer, MEMBER)
    response = client.post(
        "/_kit/sidebar",
        data={"pk_csrf": _csrf(client), "sidebar": "pinned"},
        headers={"Referer": "https://evil.example.invalid/catalog"},
    )
    assert response.headers["location"] == "/"


@pytest.mark.parametrize(("form", "value"), [("appearance", "dark"), ("language", "en")])
def test_appearance_and_language_are_changed_in_my_area(
    client: TestClient, issuer: FakeIssuer, form: str, value: str
) -> None:
    _signed_in(client, issuer, MEMBER)
    response = client.post(f"/_kit/{form}", data={"pk_csrf": _csrf(client), form: value})
    assert response.status_code == 303
    assert response.headers["location"] == "https://me.example.test/"
    assert "set-cookie" not in response.headers
    bad = client.post(f"/_kit/{form}", data={"pk_csrf": _csrf(client), form: "purple"})
    assert bad.status_code == 422


# --- help and terms (DAT-28-A3, PLT-27, RE-76) --------------------------------


def test_help_lists_the_terms_of_data_from_the_kit_glossary(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, MEMBER)
    main = _main(client.get("/help", headers=HTML).text)
    glossary = load_glossary()
    for entry_id in ("kennzahl", "kennzahlenkatalog", "datensatz", "anbindung", "nachweis"):
        part = glossary.by_id[entry_id].lang("de")
        assert f"<dt>{part.term}</dt>" in main
        assert part.definition in main
    english = _main(client.get("/help", headers={**HTML, "Accept-Language": "en"}).text)
    assert "<dt>Metric</dt>" in english


def test_catalogs_have_the_same_keys_in_both_languages() -> None:
    de, en = load_catalog("de"), load_catalog("en")
    assert set(de) == set(en)
    assert all(text.strip() for text in [*de.values(), *en.values()])


def test_word_check_of_the_interface_has_no_findings() -> None:
    findings = check_module(
        ROOT,
        export_dir=CATALOG_DIR.relative_to(ROOT),
        map_path=MAP_FILE.relative_to(ROOT),
        excludes=("**/tests/**", "**/vendor/**", "spikes/**", "**/.venv/**"),
    )
    errors = [f.as_dict() for f in findings if f.severity == "error"]
    assert errors == []
