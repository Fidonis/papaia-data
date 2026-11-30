"""States, messages and the accessibility baseline of Data's pages (PLT-73, PLT-75, PLT-76).

- The five states of the kit (oberflaeche 2.4): "Kein Zugang" (403) and
  "Nicht gefunden oder nicht erlaubt" (404) are pages inside the frame with
  the kit's fixed texts in the person's language, the contact point of the
  installation and the reference line; a signed-out browser is sent to the
  sign-in and comes back to exactly the address it asked for.
- Messages follow pattern 8: three parts in fixed order, the consequence
  sentence from the kit's closed list, and no part 1 or 2 matches a
  forbidden pattern (status code alone, stack trace, key name, ...).
- Pages that show nothing yet are empty states after pattern 6.
- Every page of the page list, every state page and the error page pass the
  structure rules of `a11y_baseline` in both languages and both themes.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from a11y_baseline import problems
from fastapi.testclient import TestClient
from identity_double import PUBLIC, STUDIO, FakeClock, FakeIssuer, wire
from papaia_kit import contract_dir
from papaia_kit.authz import CORRELATION_HEADER
from papaia_kit.errors import find_forbidden_patterns
from papaia_kit.ui.patterns import Example, check_example, load_patterns, parse_example

from papaia_data.app import Services, create_app
from papaia_data.health import HealthMonitor
from papaia_data.identity import SESSION_COOKIE
from papaia_data.ui import csrf_token, states
from papaia_data.ui.texts import load_catalog

HTML = {"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"}
MEMBER, ALL = ["data-member"], ["data-member", "data-reviewer", "data-admin"]
PAGES = ("/", "/catalog", "/reviews", "/admin/integrations", "/admin/settings", "/help")
EMPTY_PAGES = ("/catalog", "/reviews", "/admin/integrations", "/admin/settings")
INSTALLATION = "Musterfirma"
STATE_TITLES = {
    "no_access": {"de": "Kein Zugang", "en": "No access"},
    "not_found": {"de": "Nicht gefunden oder nicht erlaubt", "en": "Not found or not permitted"},
    "invalid": {"de": "Angaben passen nicht", "en": "Details do not fit"},
}


def _reference_catalog() -> dict[str, Any]:
    raw = (contract_dir() / "shell" / "inputs" / "rs-anna-de-light.json").read_text("utf-8")
    catalog: dict[str, Any] = json.loads(raw)["catalog"]
    return catalog


def _services(issuer: FakeIssuer, clock: FakeClock, catalog_file: Path) -> Services:
    async def up() -> bool:
        return True

    return wire(
        HealthMonitor(database=up, identity=up, clock=clock), issuer, catalog_file=catalog_file
    )


@pytest.fixture
def client(issuer: FakeIssuer, clock: FakeClock, tmp_path: Path) -> TestClient:
    (tmp_path / "services.json").write_text(json.dumps(_reference_catalog()), "utf-8")
    app = create_app(_services(issuer, clock, tmp_path / "services.json"))
    return TestClient(app, base_url=PUBLIC, follow_redirects=False)


def _signed_in(client: TestClient, issuer: FakeIssuer, roles: list[str] | None) -> TestClient:
    issuer.person_roles = roles
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    assert client.get("/auth/callback", params=answer).status_code == 303
    return client


def _show(client: TestClient, lang: str, theme: str) -> None:
    client.cookies.set("pk_ui", f"{theme}.{lang}.e1")


def _main(page: str) -> str:
    match = re.search(r'<main id="pk-main"[^>]*>(.*?)</main>', page, re.S)
    assert match, "no main landmark"
    return match.group(1)


def _parts(page: str) -> list[tuple[str, str]]:
    """`data-pk-part` name and visible text of each part, in document order."""
    main = _main(page)
    found = []
    for name in re.findall(r'data-pk-part="(\w+)"', main):
        match = re.search(rf'<(p|span) data-pk-part="{name}">(.*?)</\1>', main, re.S)
        assert match, name
        found.append((name, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", match.group(2))).strip()))
    return found


def _state(pattern: str, state: str) -> Any:
    (found,) = (p for p in load_patterns() if p.id == pattern)
    return found.states[state]


def _as_example(page: str) -> Example:
    """Page header and main of a page as one example of the kit's pattern check."""
    header = re.search(r'<header class="pk-page-header".*?</header>', page, re.S)
    assert header
    markup = f'<section data-pk-example="page">{header.group(0)}{_main(page)}</section>'
    return parse_example(markup)["page"]


def _invalid_sidebar(client: TestClient, headers: dict[str, str]) -> Any:
    key = client.cookies.get(SESSION_COOKIE)
    assert key
    return client.post(
        "/_kit/sidebar", data={"pk_csrf": csrf_token(key), "sidebar": "wide"}, headers=headers
    )


# --- "Kein Zugang" in the frame (PLT-59-A3, PLT-82) ------------------------------


@pytest.mark.parametrize("lang", ["de", "en"])
def test_no_access_is_a_page_in_the_frame(
    client: TestClient, issuer: FakeIssuer, lang: str
) -> None:
    _signed_in(client, issuer, MEMBER)
    _show(client, lang, "light")
    response = client.get("/admin/settings", headers=HTML)
    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert "script-src 'self'" in response.headers["content-security-policy"]
    page = response.text
    title = STATE_TITLES["no_access"][lang]
    assert f"<title>{title} – Data – {INSTALLATION}</title>" in page
    for zone in ("brand", "switcher", "nav", "footer", "page-header"):
        assert f'data-pk-zone="{zone}"' in page, zone
    assert check_example(_as_example(page), _state("error", "no_access"), lang) == []
    cid = response.headers[CORRELATION_HEADER]
    label = {"de": "Kennung", "en": "Reference"}[lang]
    assert _parts(page) == [("id", f"{label}: {cid}")]
    contact = {"de": "Zugang erhalten Sie über", "en": "You can get access through"}[lang]
    assert f"{contact} IT-Service Musterfirma." in _main(page)
    # No object of Data on the page: no list, no table, no form in the content.
    assert not re.search(r"<(ul|ol|table|form)\b", _main(page))


def test_no_access_without_a_contact_point_says_so(
    issuer: FakeIssuer, clock: FakeClock, tmp_path: Path
) -> None:
    catalog = _reference_catalog()
    del catalog["branding"]["contact"]
    (tmp_path / "services.json").write_text(json.dumps(catalog), "utf-8")
    app = create_app(_services(issuer, clock, tmp_path / "services.json"))
    client = _signed_in(TestClient(app, base_url=PUBLIC, follow_redirects=False), issuer, MEMBER)
    response = client.get("/reviews", headers=HTML)
    assert response.status_code == 403
    assert "Ansprechstelle nicht hinterlegt." in _main(response.text)


def test_no_access_is_the_same_page_for_a_person_without_any_data_role(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, ["papaia-auditor"])
    response = client.get("/", headers=HTML)
    assert response.status_code == 403
    assert "Sie haben keinen Zugang zu Data." in _main(response.text)
    # The navigation shows the fixed first row only: no group of Data.
    assert "nav-g1" not in response.text


def test_a_bearer_request_is_answered_with_the_envelope(
    client: TestClient, issuer: FakeIssuer
) -> None:
    token = issuer.person_token(azp=STUDIO, aud="papaia-data", roles=MEMBER)
    response = client.get("/reviews", headers={**HTML, "Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    assert response.json()["code"] == "PK-ACCESS-001"


# --- "Nicht gefunden oder nicht erlaubt" (PLT-59-A3, PLT-76 pattern 8) -----------


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("path", ["/metrics/unknown-metric", "/admin/audit", "/projects/unknown"])
def test_an_unknown_address_is_the_not_found_page_in_the_frame(
    client: TestClient, issuer: FakeIssuer, lang: str, path: str
) -> None:
    _signed_in(client, issuer, ALL)
    _show(client, lang, "dark")
    response = client.get(path, headers=HTML)
    assert response.status_code == 404
    page = response.text
    title = STATE_TITLES["not_found"][lang]
    assert f"<title>{title} – Data – {INSTALLATION}</title>" in page
    assert 'data-theme="dark"' in page
    assert check_example(_as_example(page), _state("error", "not_found"), lang) == []
    assert _parts(page)[-1][1].endswith(response.headers[CORRELATION_HEADER])
    assert "unknown-metric" not in page


def test_a_signed_out_browser_comes_back_to_exactly_the_object(
    client: TestClient, issuer: FakeIssuer
) -> None:
    response = client.get("/metrics/m-17?version=3", headers=HTML)
    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login?next=%2Fmetrics%2Fm-17%3Fversion%3D3"
    issuer.person_roles = MEMBER
    started = client.get(response.headers["location"])
    answer = issuer.authorize(started.headers["location"])
    finished = client.get("/auth/callback", params=answer)
    assert finished.headers["location"] == "/metrics/m-17?version=3"


def test_an_unknown_api_address_answers_with_the_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/nothing-here")
    assert response.status_code == 404
    body = response.json()
    assert (body["code"], body["class"]) == ("PK-ACCESS-001", "forbidden_or_not_found")
    assert body["correlation_id"] == response.headers[CORRELATION_HEADER]
    assert response.headers["cache-control"] == "no-store"


def test_other_framework_errors_keep_their_status(client: TestClient) -> None:
    response = client.put("/help", headers=HTML)
    assert response.status_code == 405


# --- pattern 8 for a refused form (PLT-62-A5) -------------------------------------


@pytest.mark.parametrize("lang", ["de", "en"])
def test_a_refused_form_shows_pattern_8_in_the_frame(
    client: TestClient, issuer: FakeIssuer, lang: str
) -> None:
    _signed_in(client, issuer, MEMBER)
    _show(client, lang, "light")
    response = _invalid_sidebar(client, HTML)
    assert response.status_code == 422
    assert "set-cookie" not in response.headers
    page = response.text
    assert f"<title>{STATE_TITLES['invalid'][lang]} – Data – {INSTALLATION}</title>" in page
    assert '<div class="pk-error" role="alert">' in _main(page)
    # The copy button of part 3 is optional in the kit's macro; every element
    # the pattern requires besides it is there.
    assert check_example(_as_example(page), _state("error", "default"), lang) in (
        [],
        ["missing text copy_reference"],
    )
    parts = _parts(page)
    assert [name for name, _ in parts] == ["what", "consequence", "todo", "id"]
    consequence = {"de": "Es wurde nichts gespeichert.", "en": "Nothing was saved."}[lang]
    assert parts[1][1] == consequence
    assert parts[0][1].endswith(consequence)
    assert parts[3][1].endswith(response.headers[CORRELATION_HEADER])
    for _, text in parts[:3]:
        assert find_forbidden_patterns(text, "message") == []


def test_a_refused_form_still_answers_a_client_with_the_envelope(
    client: TestClient, issuer: FakeIssuer
) -> None:
    _signed_in(client, issuer, MEMBER)
    response = _invalid_sidebar(client, {})
    assert response.status_code == 422
    assert response.json()["code"] == "PK-INPUT-001"


# --- empty states (pattern 6) ------------------------------------------------------


@pytest.mark.parametrize("path", EMPTY_PAGES)
def test_pages_without_content_are_empty_states(
    client: TestClient, issuer: FakeIssuer, path: str
) -> None:
    _signed_in(client, issuer, ALL)
    page = client.get(path, headers=HTML).text
    assert check_example(_as_example(page), _state("empty", "default"), "de") == []
    sentences = re.findall(r"<p>(.*?)</p>", _main(page), re.S)
    assert len(sentences) == 1


# --- forbidden patterns over every shown text (PLT-62-A5, W5) ---------------------


@pytest.mark.parametrize("lang", ["de", "en"])
def test_no_text_of_the_interface_matches_a_forbidden_pattern(lang: str) -> None:
    # A text is checked as shown: its named placeholders ({title}) are filled first.
    hits = {
        key: [
            hit.pattern for hit in find_forbidden_patterns(re.sub(r"\{\w+\}", "Wert", text), "text")
        ]
        for key, text in load_catalog(lang).items()
    }
    assert {key: found for key, found in hits.items() if found} == {}


# --- accessibility baseline over the page list (PLT-61-A1, A2, A4, A6) ------------


def _page_title(lang: str, path: str) -> str:
    key = {
        "/": "overview",
        "/catalog": "catalog",
        "/reviews": "reviews",
        "/admin/integrations": "integrations",
        "/admin/settings": "settings",
        "/help": "help",
    }[path]
    return load_catalog(lang)[f"page.{key}.title"]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("path", PAGES)
def test_every_page_passes_the_baseline(
    client: TestClient, issuer: FakeIssuer, path: str, lang: str, theme: str
) -> None:
    _signed_in(client, issuer, ALL)
    _show(client, lang, theme)
    response = client.get(path, headers=HTML)
    assert response.status_code == 200
    title = f"{_page_title(lang, path)} – Data – {INSTALLATION}"
    assert problems(response.text, lang=lang, title=title) == []


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("state", ["no_access", "not_found", "invalid"])
def test_every_state_page_passes_the_baseline(
    client: TestClient, issuer: FakeIssuer, state: str, lang: str, theme: str
) -> None:
    _signed_in(client, issuer, MEMBER)
    _show(client, lang, theme)
    if state == "no_access":
        response = client.get("/admin/settings", headers=HTML)
    elif state == "not_found":
        response = client.get("/nowhere", headers=HTML)
    else:
        response = _invalid_sidebar(client, HTML)
    title = f"{STATE_TITLES[state][lang]} – Data – {INSTALLATION}"
    assert problems(response.text, lang=lang, title=title) == []


def test_the_baseline_finds_what_it_checks() -> None:
    page = (
        '<!doctype html><html lang="en"><head><meta name="viewport" '
        'content="width=device-width, maximum-scale=1"><title>X</title><style>a{}</style>'
        '</head><body><button></button><a class="pk-skip" href="#pk-main">Skip</a>'
        '<nav><a href="#gone" tabindex="2">Go</a></nav><main id="pk-main"><h1>A</h1>'
        '<h3 id="d">B</h3><h4 id="d">C</h4><input id="f"><img src="x">'
        '<svg><use href="#s"></use></svg><p style="color:red" onclick="x()">t</p>'
        "<script>alert(1)</script></main><main></main></body></html>"
    )
    found = problems(page, lang="de", title="Y")
    for expected in (
        "inline style element",
        "button without an accessible name",
        "first focusable element is not the skip link",
        "nav without a name",
        "positive tabindex on a",
        "href points at missing id 'gone'",
        "heading level skipped: h1 to h3",
        "duplicate id 'd'",
        "field 'f' without a label",
        "img without alt",
        "symbol not hidden from assistive technology",
        "style attribute on p",
        "event handler attribute on p",
        "inline script",
        "2 main elements",
        "lang is 'en', expected 'de'",
        "title is 'X', expected 'Y'",
        "viewport blocks zoom",
    ):
        assert any(item.startswith(expected) for item in found), expected


def test_the_known_list_of_the_browser_audit_accepts_nothing_serious() -> None:
    known = Path(__file__).resolve().parents[3] / "ui" / "a11y-known.yaml"
    entries = [
        line for line in known.read_text("utf-8").splitlines() if line and not line.startswith("#")
    ]
    assert entries == []


# --- contact point of the installation (PLT-82) ----------------------------------


class _Branded:
    """Stand-in for a catalog: only `branding` is read."""

    def __init__(self, branding: Any) -> None:
        self.branding = branding


@pytest.mark.parametrize(
    "branding",
    [
        None,
        {},
        {"contact": "IT-Service"},
        {"contact": {"name": 17}},
        {"contact": {"name": "  "}},
        {"contact": {"name": "x" * 201}},
        {"contact": {"name": "IT\nService"}},
    ],
    ids=["no-branding", "no-contact", "not-a-mapping", "not-a-text", "blank", "long", "two-lines"],
)
def test_an_unusable_contact_point_counts_as_not_set(branding: Any) -> None:
    assert states.contact_of(_Branded(branding)) is None  # type: ignore[arg-type]
    shown = states.no_access("de", _Branded(branding), "c7a1e2")  # type: ignore[arg-type]
    assert "Ansprechstelle nicht hinterlegt." in shown.content


def test_a_contact_point_the_kit_refuses_counts_as_not_set() -> None:
    # A zero-width space passes the length check but not the kit's value check.
    catalog = _Branded({"contact": {"name": "IT\u200bService"}})
    assert states.contact_of(catalog) == "IT\u200bService"  # type: ignore[arg-type]
    shown = states.no_access("en", catalog, "c7a1e2")  # type: ignore[arg-type]
    assert "No contact point has been set." in shown.content
