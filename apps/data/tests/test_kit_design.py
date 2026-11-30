"""Kit 0.1.0 in Data: version stamp, specimen page, brand label, macros, page list.

PLT-83 (meta `papaia-kit` on every page, conformance through the kit's
browser tool), PLT-24-A2 (no own value for a kit variable, stamp equal to the
bill of materials), DAT-28-A1 (no copy of the design files), F-D16 and
interface spec 3.6/3.8. The browser run of `pk-conform --design` needs a
running console (`make design`); this file checks what that run reads.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tomllib
import zipfile
from contextlib import ExitStack
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import design_serve
import papaia_kit
import pytest
from fastapi.testclient import TestClient
from identity_double import PUBLIC, FakeClock, FakeIssuer, wire
from markupsafe import Markup
from papaia_kit import contract_dir, ui_dist_dir
from papaia_kit.ui.pages import load_part
from papaia_kit.ui.specimen import check_specimen_markup, load_specimen

from papaia_data.app import Services, create_app
from papaia_data.authz import RULES
from papaia_data.health import HealthMonitor
from papaia_data.projects.dialog import MAX_TITLE
from papaia_data.projects.pages import MAX_SEARCH
from papaia_data.suggest.api import MAX_QUESTION
from papaia_data.ui import routes, templating
from papaia_data.ui.texts import load_catalog

ROOT = Path(__file__).resolve().parents[3]
VERSION = "0.1.0"
STYLESHEET = f"/_kit/{VERSION}/css/papaia-kit.css"
HTML = {"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"}
ALL_ROLES = ["data-member", "data-reviewer", "data-admin"]
# Every page of the console, the specimen page and the two state pages.
PAGES = (
    "/",
    "/catalog",
    "/reviews",
    "/admin/integrations",
    "/admin/settings",
    "/help",
    "/_kit/specimen",
)


def _reference_catalog() -> dict[str, Any]:
    raw = (contract_dir() / "shell" / "inputs" / "rs-anna-de-light.json").read_text("utf-8")
    catalog: dict[str, Any] = json.loads(raw)["catalog"]
    return catalog


@pytest.fixture
def services(issuer: FakeIssuer, clock: FakeClock, tmp_path: Path) -> Services:
    folder = tmp_path / "platform"
    folder.mkdir()
    (folder / "services.json").write_text(json.dumps(_reference_catalog()), "utf-8")

    async def up() -> bool:
        return True

    return wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        catalog_file=folder / "services.json",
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


class _Stamp(HTMLParser):
    """Meta `papaia-kit`, the stylesheets and the brand link of a page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: list[str] = []
        self.sheets: list[str] = []
        self.brand_label: str | None = None
        self.brand_text = ""
        self._in_brand = 0
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "meta" and values.get("name") == "papaia-kit":
            self.meta.append(values.get("content") or "")
        if tag == "link" and values.get("rel") == "stylesheet":
            self.sheets.append(values.get("href") or "")
        if tag == "div" and values.get("data-pk-zone") == "brand":
            self._in_brand = 1
        elif self._in_brand and tag == "a" and self.brand_label is None:
            self.brand_label = values.get("aria-label")
            self._in_brand = 2

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_brand == 2:  # noqa: PLR2004 - inside the brand link
            self._in_brand = 3

    def handle_data(self, data: str) -> None:
        if self._in_brand == 2:  # noqa: PLR2004 - inside the brand link
            self.brand_text += data


def _stamp(html: str) -> _Stamp:
    parser = _Stamp()
    parser.feed(html)
    parser.close()
    return parser


def _visible(text: str) -> str:
    return " ".join(text.split())


# -- version stamp (PLT-83-A5, PLT-24-A2) -----------------------------------------------


def test_the_console_runs_the_vendored_kit() -> None:
    lock = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))
    assert lock["version"] == VERSION
    assert papaia_kit.__version__ == VERSION
    assert routes.KIT_VERSION == VERSION


@pytest.mark.parametrize("path", PAGES)
def test_every_page_carries_the_kit_version_and_stylesheet(
    client: TestClient, issuer: FakeIssuer, path: str
) -> None:
    _signed_in(client, issuer, ALL_ROLES)
    response = client.get(path, headers=HTML)
    assert response.status_code == 200, response.text
    stamp = _stamp(response.text)
    assert stamp.meta == [VERSION]
    assert stamp.sheets == [STYLESHEET]


@pytest.mark.parametrize(("path", "status"), [("/reviews", 403), ("/nowhere", 404)])
def test_state_pages_carry_the_kit_version_and_stylesheet(
    client: TestClient, issuer: FakeIssuer, path: str, status: int
) -> None:
    _signed_in(client, issuer, ["data-member"])
    response = client.get(path, headers=HTML)
    assert response.status_code == status
    stamp = _stamp(response.text)
    assert (stamp.meta, stamp.sheets) == ([VERSION], [STYLESHEET])


# -- specimen page (interface spec 3.5, contract/specimen.md) ---------------------------


def test_specimen_is_served_from_the_vendored_kit(client: TestClient, issuer: FakeIssuer) -> None:
    _signed_in(client, issuer, ["data-member"])
    response = client.get("/_kit/specimen", headers=HTML)
    assert response.status_code == 200
    assert response.headers["content-security-policy"].startswith("default-src 'none'")
    html = response.text
    assert check_specimen_markup(html, load_specimen()) == []
    # Inside Data's own frame, with the kit's sprite of the served version.
    assert f'<meta name="papaia-kit" content="{VERSION}">' in html
    assert 'data-pk-zone="nav"' in html and "Data" in html
    assert f"/_kit/{VERSION}/icons/sprite.svg#pk-icon-" in html
    assert html.count("<h1>") == 1


def test_specimen_follows_the_page_language(client: TestClient, issuer: FakeIssuer) -> None:
    _signed_in(client, issuer, ["data-member"])
    client.cookies.set("pk_ui", "light.en.etag1", domain="data.example.invalid")
    html = client.get("/_kit/specimen", headers=HTML).text
    assert '<html lang="en"' in html
    assert check_specimen_markup(html, load_specimen()) == []


def test_specimen_needs_a_session(client: TestClient) -> None:
    response = client.get("/_kit/specimen", headers=HTML)
    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login?next=%2F_kit%2Fspecimen"
    assert client.get("/_kit/specimen").status_code == 401


def test_specimen_has_a_rule_for_every_role() -> None:
    (rule,) = [r for r in RULES if r.path == "/_kit/specimen"]
    assert rule.method == "GET"
    assert rule.operation == "view_specimen"
    assert set(rule.roles) == {"data-member", "data-author", "data-reviewer", "data-admin"}


# -- brand link (contract/shell/shell.md section 4, WCAG 2.5.3) -------------------------


@pytest.mark.parametrize("path", PAGES)
def test_brand_link_name_starts_with_its_visible_text(
    client: TestClient, issuer: FakeIssuer, path: str
) -> None:
    _signed_in(client, issuer, ALL_ROLES)
    stamp = _stamp(client.get(path, headers=HTML).text)
    assert stamp.brand_label == "Musterfirma Testinstallation, Übersicht"
    assert stamp.brand_label.startswith(_visible(stamp.brand_text))
    assert _visible(stamp.brand_text) == "Musterfirma Testinstallation"


def _sidebar(html: str) -> str:
    match = re.search(r'<aside id="pk-sidebar".*?</aside>', html, re.S)
    assert match is not None
    # The marker of the current page is the only part that differs between pages.
    return re.sub(r' aria-current="page"', "", match.group(0))


@pytest.mark.parametrize("path", ["/ask", "/projects"])
def test_the_question_pages_carry_the_frame_of_the_overview(
    client: TestClient, issuer: FakeIssuer, path: str
) -> None:
    # The pages of the guided dialog once showed the product name and no symbols in
    # the sidebar; they share the brand, the switcher and the symbols of the overview.
    _signed_in(client, issuer, ALL_ROLES)
    overview = client.get("/", headers=HTML).text
    response = client.get(path, headers=HTML)
    assert response.status_code == 200, response.text
    stamp = _stamp(response.text)
    assert stamp.brand_label == "Musterfirma Testinstallation, Übersicht"
    assert _visible(stamp.brand_text) == "Musterfirma Testinstallation"
    sidebar = _sidebar(response.text)
    assert f"/_kit/{VERSION}/icons/sprite.svg#pk-icon-" in sidebar
    assert sidebar == _sidebar(overview)


def test_brand_link_name_in_english(client: TestClient, issuer: FakeIssuer) -> None:
    _signed_in(client, issuer, ["data-member"])
    client.cookies.set("pk_ui", "dark.en.etag1", domain="data.example.invalid")
    stamp = _stamp(client.get("/", headers=HTML).text)
    assert stamp.brand_label == "Musterfirma Testinstallation, overview"


def test_fallback_brand_without_a_suffix(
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
        TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False),
        issuer,
        ["data-member"],
    )
    for path in ("/", "/_kit/specimen"):
        stamp = _stamp(client.get(path, headers=HTML).text)
        assert stamp.brand_label == "papaia, Übersicht"
        assert _visible(stamp.brand_text) == "papaia"


# -- served kit files equal the wheel; no own value for a kit variable ------------------


def _wheel_record() -> dict[str, str]:
    lock = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))
    with zipfile.ZipFile(ROOT / lock["files"][0]["path"]) as wheel:
        (record,) = [n for n in wheel.namelist() if n.endswith(".dist-info/RECORD")]
        lines = wheel.read(record).decode("utf-8").splitlines()
    digests: dict[str, str] = {}
    for line in lines:
        name, digest, _ = line.rsplit(",", 2)
        if digest:
            digests[name] = digest.removeprefix("sha256=")
    return digests


def test_served_kit_files_equal_the_wheel(client: TestClient) -> None:
    record = _wheel_record()
    served = 0
    for folder, suffixes in routes.ASSETS.items():
        for path in sorted((ui_dist_dir() / folder).iterdir()):
            if path.suffix not in suffixes:
                continue
            response = client.get(f"/_kit/{VERSION}/{folder}/{path.name}")
            assert response.status_code == 200, path.name
            digest = base64.urlsafe_b64encode(hashlib.sha256(response.content).digest())
            name = f"papaia_kit/_data/dist/{folder}/{path.name}"
            assert record[name] == digest.decode().rstrip("="), name
            served += 1
    assert served >= 10


def test_served_kit_aligns_numeric_table_cells_to_the_end(client: TestClient) -> None:
    # Kit 0.1.0: `.pk-table .pk-num` outranks the start alignment of table
    # cells, so the value column of the dialog preview is end-aligned.
    css = client.get(STYLESHEET).text
    rule = re.search(r"\.pk-num,\s*\.pk-table \.pk-num\s*\{([^}]*)\}", css)
    assert rule is not None
    assert "text-align: end;" in rule.group(1)
    preview = (ROOT / "apps/data/src/papaia_data/ui/templates/data/dialog-preview.html").read_text(
        encoding="utf-8"
    )
    assert '<td class="pk-num">' in preview and '<th scope="col" class="pk-num">' in preview


# -- the three shell fixes of the final kit 0.1.0 ---------------------------------------


def test_served_kit_indents_quotes_in_the_content_and_in_dialogs(client: TestClient) -> None:
    # The question page quotes the person's question in a <blockquote>; the final
    # kit indents it at the inline start with a start border.
    css = client.get(STYLESHEET).text
    rule = re.search(
        r":where\(\.pk-body #pk-main, dialog\.pk-dialog\) blockquote\s*\{([^}]*)\}", css
    )
    assert rule is not None
    body = rule.group(1)
    assert "margin-inline: 0;" in body
    assert "padding-inline-start: var(--pk-space-4);" in body
    assert "border-inline-start: var(--pk-space-1) solid var(--pk-color-border);" in body
    question = ROOT / "apps/data/src/papaia_data/ui/templates/data/dialog-question.html"
    assert "<blockquote>" in question.read_text(encoding="utf-8")


class _Footer(HTMLParser):
    """The appearance switch and the mobile menu button (a link to the sidebar)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.switch: dict[str, str | None] = {}
        self.switch_text = ""
        self.menu: dict[str, str | None] | None = None
        self.menu_text = ""
        self.menu_icons: list[str] = []
        self._in: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "button" and values.get("name") == "appearance":
            self.switch, self._in = values, "switch"
        elif tag == "a" and "pk-menu-button" in (values.get("class") or "").split():
            self.menu, self._in = values, "menu"
        elif tag == "use" and self._in == "menu":
            self.menu_icons.append(values.get("href") or "")

    def handle_endtag(self, tag: str) -> None:
        if (tag, self._in) in {("button", "switch"), ("a", "menu")}:
            self._in = None

    def handle_data(self, data: str) -> None:
        if self._in == "switch":
            self.switch_text += data
        elif self._in == "menu":
            self.menu_text += data


def _footer(html: str) -> _Footer:
    parser = _Footer()
    parser.feed(html)
    parser.close()
    return parser


@pytest.mark.parametrize(
    ("cookie", "label", "value"),
    [
        # No stored choice and "system" render like light; shell.js corrects the
        # label from prefers-color-scheme with the two labels on the button.
        (None, "Dunkler Modus", "dark"),
        ("system.de.etag1", "Dunkler Modus", "dark"),
        ("light.de.etag1", "Dunkler Modus", "dark"),
        ("dark.de.etag1", "Heller Modus", "light"),
        ("light.en.etag1", "Dark mode", "dark"),
        ("dark.en.etag1", "Light mode", "light"),
    ],
)
def test_the_appearance_switch_names_the_appearance_it_turns_on(
    client: TestClient, issuer: FakeIssuer, cookie: str | None, label: str, value: str
) -> None:
    _signed_in(client, issuer, ["data-member"])
    if cookie:
        client.cookies.set("pk_ui", cookie, domain="data.example.invalid")
    english = ".en." in (cookie or "")
    dark_label, light_label = (
        ("Dark mode", "Light mode") if english else ("Dunkler Modus", "Heller Modus")
    )
    for path in ("/", "/help", "/ask"):
        footer = _footer(client.get(path, headers=HTML).text)
        assert _visible(footer.switch_text) == label, path
        assert footer.switch.get("value") == value
        assert "aria-label" not in footer.switch
        assert footer.switch.get("data-pk-label-dark") == dark_label
        assert footer.switch.get("data-pk-label-light") == light_label


def test_served_shell_script_follows_the_system_setting(client: TestClient) -> None:
    script = client.get(f"/_kit/{VERSION}/js/shell.js").text
    assert "prefers-color-scheme" in script
    assert "data-pk-label-dark" in script or "pkLabelDark" in script


@pytest.mark.parametrize(("cookie", "label"), [(None, "Menü"), ("light.en.etag1", "Menu")])
def test_the_menu_button_reads_menu_next_to_its_symbol(
    client: TestClient, issuer: FakeIssuer, cookie: str | None, label: str
) -> None:
    _signed_in(client, issuer, ["data-member"])
    if cookie:
        client.cookies.set("pk_ui", cookie, domain="data.example.invalid")
    footer = _footer(client.get("/", headers=HTML).text)
    assert footer.menu is not None
    assert footer.menu.get("aria-controls") == "pk-sidebar"
    assert _visible(footer.menu_text) == label
    assert footer.menu_icons == [f"/_kit/{VERSION}/icons/sprite.svg#pk-icon-menu"]


def _kit_variables() -> set[str]:
    css = (ui_dist_dir() / "css" / "papaia-kit.css").read_text(encoding="utf-8")
    names = set(re.findall(r"(--pk-[a-z0-9-]+)\s*:", css))
    return {n for n in names if re.match(r"--pk-(color|radius|font)", n)}


def test_no_own_value_for_a_kit_colour_radius_or_font_variable() -> None:
    variables = _kit_variables()
    assert "--pk-color-primary" in variables and "--pk-font-body" in variables
    tracked = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "--", "apps", "ui", "deploy"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    defining = re.compile(r"(--pk-[a-z0-9-]+)\s*:")
    found = []
    for name in tracked:
        path = ROOT / name
        if path.suffix not in {".css", ".html", ".j2", ".js", ".py"} or not path.is_file():
            continue
        found += [(name, v) for v in defining.findall(path.read_text("utf-8")) if v in variables]
    assert found == []


# -- the kit's macros in Data's environment ---------------------------------------------


def test_environment_offers_the_kit_macros() -> None:
    env = templating.templates
    assert "pk_ui" in env.globals and "pk_text" in env.globals
    html = env.from_string(
        '{% import "pk/components.html" as pk with context %}'
        '{{ pk.button("Speichern", variant="primary", type="submit") }}{{ pk.icon("check") }}'
    ).render(pk_lang="de", pk_csrf="t")
    assert 'type="submit"' in html and "Speichern" in html
    assert f"/_kit/{VERSION}/icons/sprite.svg#pk-icon-check" in html


def test_kit_macros_escape_values() -> None:
    html = templating.templates.from_string(
        '{% import "pk/components.html" as pk with context %}{{ pk.button(label) }}'
    ).render(pk_lang="de", label="<b>x</b>")
    assert "<b>" not in html and "&lt;b&gt;" in html


def test_own_templates_win_over_the_kit() -> None:
    env = templating.templates
    assert env.loader is not None
    _, filename, _ = env.loader.get_source(env, "data/overview.html")
    assert filename is not None
    assert Path(filename).is_relative_to(ROOT / "apps" / "data" / "src")


# -- page list (kit contract/pages.md) --------------------------------------------------


def _page_list() -> dict[str, Any]:
    return load_part((ROOT / "ui" / "pages.yaml").read_bytes())


def test_page_list_is_a_valid_part_of_the_kit() -> None:
    part = _page_list()
    assert part["module"] == "data"
    rows = {row.get("path") or row.get("state"): row for row in part["pages"]}
    # Overview, help, notice (the empty state of a page without content yet),
    # specimen, the state page "Kein Zugang" and the pages of the guided dialog.
    assert set(rows) == {
        "/",
        "/help",
        "/catalog",
        "/_kit/specimen",
        "no_access",
        "/ask",
        "/projects",
        "/projects/{project_id}/steps/{step}",
    }
    assert rows["/projects"]["kinds"] == ["tabelle"]
    assert rows["/projects/{project_id}/steps/{step}"]["kinds"] == ["formular"]
    walk = {path["name"]: path for path in part["leitweg"]}
    assert [s["path"] for s in walk["ask_a_question"]["steps"]] == [
        "/",
        "/ask",
        "/projects/{project_id}/steps/{step}",
        "/projects/{project_id}/steps/{step}",
        "/projects/{project_id}/steps/{step}",
        "/projects/{project_id}/steps/{step}",
        "/projects/{project_id}/steps/{step}",
    ]
    assert rows["/catalog"]["kinds"] == ["zustand"]
    assert rows["no_access"]["kinds"] == ["zustand"]


def test_every_listed_path_is_a_page_route_of_data() -> None:
    gets = {r.path for r in RULES if r.method == "GET"}
    for row in _page_list()["pages"]:
        if "path" in row:
            assert row["path"] in gets, row["path"]


def test_page_list_titles_are_keys_of_the_catalogs() -> None:
    for row in _page_list()["pages"]:
        key = row["title_key"]
        if key.startswith("pk."):
            continue  # the kit's own pages and states carry the kit's texts
        assert all(key in load_catalog(lang) for lang in ("de", "en")), key


# -- the console for the browser run ----------------------------------------------------


def test_design_serve_signs_a_person_in_and_writes_a_storage_state(tmp_path: Path) -> None:
    with ExitStack() as stack:
        app, issuer = design_serve.build(tmp_path, 57920, stack)
        with TestClient(app, base_url=PUBLIC, follow_redirects=False) as c:
            cookies = design_serve.sign_in(c, issuer)
            page = c.get("/", headers=HTML)
            assert page.status_code == 200
            assert _stamp(page.text).meta == [VERSION]
            # Every group of the navigation: the person has every role.
            assert 'href="/admin/settings"' in page.text and 'href="/reviews"' in page.text
    state = design_serve.storage_state(cookies)
    assert state["origins"] == []
    assert state["cookies"], "no session cookie"
    for cookie in state["cookies"]:
        assert cookie["domain"] == "127.0.0.1"
        assert cookie["name"].startswith("__Host-")
        assert cookie["httpOnly"] is True and cookie["secure"] is True


def test_design_serve_walks_a_project_to_the_handover(tmp_path: Path) -> None:
    with ExitStack() as stack:
        app, issuer = design_serve.build(tmp_path, 57921, stack)
        with TestClient(app, base_url=PUBLIC, follow_redirects=False) as c:
            design_serve.sign_in(c, issuer)
            samples = design_serve.walk(c)
            assert [s.rsplit("/", 1)[1] for s in samples] == list(design_serve.STEPS)
            for sample in samples:
                assert re.fullmatch(r"/projects/p-[0-9a-f]{16}/steps/[a-z]+", sample)
                shown = c.get(sample, headers=HTML)
                assert shown.status_code == 200, sample
            preview = c.get(samples[3], headers=HTML).text
            assert 'class="pk-table"' in preview and "pk-num" in preview
            handover = c.get(samples[5], headers=HTML).text
            assert 'data-pk-confirm="object"' in handover
            overview = c.get("/", headers=HTML).text
            assert 'aria-labelledby="ov-metric-auftragswert"' in overview


def _source_double_address(tmp_path: Path) -> str:
    catalog = json.loads((tmp_path / "platform" / "services.json").read_text("utf-8"))
    (entry,) = [s for s in catalog["services"] if s.get("id") == "mssql.databases"]
    return str(entry["address"])


def test_design_serve_stops_the_source_double_with_its_stack(tmp_path: Path) -> None:
    """The SQL source double lives exactly as long as the stack it was built on."""
    with ExitStack() as stack:
        design_serve.build(tmp_path, 57922, stack)
        address = urlsplit(_source_double_address(tmp_path))
        with socket.create_connection((address.hostname, address.port), timeout=2):
            pass
    with pytest.raises(OSError):
        socket.create_connection((address.hostname, address.port), timeout=2).close()
    # No double is kept in module state, where only the interpreter's exit would close it.
    assert not [v for v in vars(design_serve).values() if isinstance(v, list) and v]


def test_design_serve_lets_the_interpreter_exit(tmp_path: Path) -> None:
    """A process that built the console ends; a double left to finalization would hang it."""
    script = (
        "import sys\nfrom contextlib import ExitStack\nfrom pathlib import Path\n"
        "import design_serve\n"
        "with ExitStack() as stack:\n"
        "    design_serve.build(Path(sys.argv[1]), 57923, stack)\n"
    )
    done = subprocess.run(  # noqa: S603 - this interpreter, fixed script
        [sys.executable, "-c", script, str(tmp_path)],
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(ROOT / "apps/data/tests"), str(ROOT / "scripts")]),
        },
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


def test_dialog_fields_keep_their_input_limits(tmp_path: Path) -> None:
    """Title, question and search stop at the server's limits in the field (PLT-61-A9)."""
    with ExitStack() as stack:
        app, issuer = design_serve.build(tmp_path, 57924, stack)
        with TestClient(app, base_url=PUBLIC, follow_redirects=False) as c:
            design_serve.sign_in(c, issuer)
            ask = c.get("/ask", headers=HTML).text
            samples = design_serve.walk(c)
            dataset = c.get(samples[1], headers=HTML).text
            preview = c.get(samples[3], headers=HTML).text
    (question,) = re.findall(r"<textarea [^>]*name=\"question\"[^>]*>", ask)
    assert f'maxlength="{MAX_QUESTION}"' in question and 'rows="3"' in question
    (search,) = re.findall(r"<input [^>]*name=\"q\"[^>]*>", dataset)
    assert f'maxlength="{MAX_SEARCH}"' in search and 'type="search"' in search
    (title,) = re.findall(r"<input [^>]*name=\"title\"[^>]*>", preview)
    assert f'maxlength="{MAX_TITLE}"' in title and "required" in title
    assert (MAX_QUESTION, MAX_SEARCH, MAX_TITLE) == (500, 100, 120)


@pytest.mark.parametrize("port", [0, 80, 1023, 65536])
def test_design_serve_takes_unprivileged_ports_only(tmp_path: Path, port: int) -> None:
    with ExitStack() as stack, pytest.raises(ValueError, match="port"):
        design_serve.build(tmp_path, port, stack)


def test_limited_puts_the_limit_on_the_one_named_control() -> None:
    field = Markup(
        '<div class="pk-field"><label for="q">Suche</label>'
        '<input type="search" id="q" name="q"></div>'
    )
    shown = templating.limited(field, "q", 100)
    assert '<input type="search" id="q" name="q" maxlength="100">' in shown
    area = Markup('<div class="pk-field"><textarea id="question" name="question"></textarea></div>')
    assert 'name="question" maxlength="500" rows="3"' in templating.limited(
        area, "question", 500, rows=3
    )


@pytest.mark.parametrize(
    ("name", "maxlength", "rows", "problem"),
    [
        ("Q", 100, None, "field name"),
        ('q" onfocus="x', 100, None, "field name"),
        ("q", 0, None, "maxlength"),
        ("q", 100_001, None, "maxlength"),
        ("q", True, None, "maxlength"),
        ("q", "100", None, "maxlength"),
        ("q", 100, 0, "rows"),
        ("q", 100, 21, "rows"),
        ("q", 100, 3, "text area"),
        ("other", 100, None, "exactly one control"),
    ],
)
def test_limited_refuses_what_is_not_a_plain_limit(
    name: Any, maxlength: Any, rows: Any, problem: str
) -> None:
    field = Markup('<div class="pk-field"><input type="search" id="q" name="q"></div>')
    with pytest.raises(ValueError, match=problem):
        templating.limited(field, name, maxlength, rows)


def test_limited_refuses_two_controls_of_one_name() -> None:
    field = Markup('<input id="a" name="q"><input id="b" name="q">')
    with pytest.raises(ValueError, match="exactly one control"):
        templating.limited(field, "q", 10)
