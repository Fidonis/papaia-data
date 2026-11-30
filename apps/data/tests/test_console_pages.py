"""Console pages built from the kit's components (DAT-28, PLT-76, PLT-75; F-D16, oberflaeche 3.5).

The overview, the help, the notices and the state pages are composed from the
macros of the vendored kit (`pk/components.html`): lead, sections with their
count, cards, badges, list rows, description lists and the empty state. The
texts, their order and the hooks of the earlier pages stay; only the markup
is the kit's. What the overview lists follows the rights of the API: datasets
and metrics for every Data role, analyses only for their responsible person.
"""

from __future__ import annotations

import asyncio
import json
import re
from html import unescape
from pathlib import Path

import pytest
from a11y_baseline import problems
from definitions_double import MemoryStore
from fastapi.testclient import TestClient
from identity_double import PERSON, PUBLIC, FakeClock, FakeIssuer, wire
from papaia_kit import contract_dir
from papaia_kit.ui.glossary import load_glossary
from test_studio_query import BEN, DATASET, _metric

from papaia_data.app import Services, create_app
from papaia_data.definitions.model import (
    Ref,
    analysis_content,
    dataset_content,
    metric_content,
)
from papaia_data.definitions.store import NewVersion, StatusChange
from papaia_data.health import HealthMonitor

HTML = {"Accept": "text/html"}
MEMBER = ["data-member"]


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def services(issuer: FakeIssuer, clock: FakeClock, tmp_path: Path, store: MemoryStore) -> Services:
    async def up() -> bool:
        return True

    raw = (contract_dir() / "shell" / "inputs" / "rs-anna-de-light.json").read_text("utf-8")
    catalog_file = tmp_path / "services.json"
    catalog_file.write_text(json.dumps(json.loads(raw)["catalog"]), "utf-8")
    monitor = HealthMonitor(database=up, identity=up, clock=clock)
    return wire(monitor, issuer, catalog_file=catalog_file, store=store)


@pytest.fixture
def client(services: Services, issuer: FakeIssuer) -> TestClient:
    client = TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)
    issuer.person_roles = list(MEMBER)
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    assert client.get("/auth/callback", params=answer).status_code == 303
    return client


def _fill(store: MemoryStore) -> None:
    """A dataset and a reviewed metric of Anna, a draft metric of Ben, one analysis each."""

    async def run() -> None:
        await store.create(
            "dataset", "auftraege", NewVersion(dataset_content(DATASET), "internal", PERSON)
        )
        refs = (Ref("auftraege", 1),)
        await store.create(
            "metric",
            "auftragswert",
            NewVersion(metric_content(_metric()), "internal", PERSON, refs),
        )
        await store.set_status(
            "metric", "auftragswert", 1, StatusChange("entwurf", "geprueft", "rolf")
        )
        draft = _metric(title="Anzahl Aufträge", aggregate="count", field=None)
        await store.create(
            "metric", "anzahl", NewVersion(metric_content(draft), "internal", BEN, refs)
        )
        for owner, object_id, title in (
            (PERSON, "a-1", "Umsatz je Region"),
            (BEN, "a-2", "Bens Blick"),
        ):
            body = {
                "title": title,
                "metrics": [{"id": "auftragswert", "version": 1}],
                "dimensions": ["region"],
                "chart": "balken",
            }
            new = NewVersion(analysis_content(body), "internal", owner, (Ref("auftragswert", 1),))
            await store.create("analysis", object_id, new)

    asyncio.run(run())


def _main(page: str) -> str:
    match = re.search(r'<main id="pk-main"[^>]*>(.*?)</main>', page, re.S)
    assert match, "no main landmark"
    return match.group(1)


def _section(main: str, section_id: str) -> str:
    match = re.search(rf'<section aria-labelledby="{section_id}">(.*?)</section>', main, re.S)
    assert match, f"no section {section_id}"
    return match.group(1)


def _shown(client: TestClient, path: str, lang: str = "de") -> str:
    answer = client.get(path, headers={**HTML, "Accept-Language": lang})
    assert answer.status_code == 200, (path, answer.status_code)
    return _main(answer.text)


# --- overview ---------------------------------------------------------------------------


def test_the_overview_starts_with_the_kit_lead(client: TestClient) -> None:
    main = _shown(client, "/")
    assert main.lstrip().startswith(
        '<p class="pk-lead">Mit Data beantworten Sie Fragen an Ihre Daten'
    )


def test_the_overview_lists_datasets_metrics_and_analyses_as_cards(
    client: TestClient, store: MemoryStore
) -> None:
    _fill(store)
    main = _shown(client, "/")
    heads = re.findall(r'<h2 id="(ov-[a-z]+)">([^<]+)</h2>', main)
    assert heads == [
        ("ov-datasets", "Datensätze"),
        ("ov-metrics", "Kennzahlen"),
        ("ov-analyses", "Meine Auswertungen"),
        ("ov-places", "Ihre Bereiche in Data"),
    ]
    counts = {
        name: re.search(
            r'<span class="pk-section-count"><data value="(\d+)">', _section(main, name)
        )
        for name in ("ov-datasets", "ov-metrics", "ov-analyses")
    }
    assert {k: m.group(1) for k, m in counts.items() if m} == {
        "ov-datasets": "1",
        "ov-metrics": "2",
        "ov-analyses": "1",
    }
    metrics = _section(main, "ov-metrics")
    assert metrics.count('<article class="pk-card"') == 2
    assert '<div class="pk-grid" data-pk-min="md">' in metrics
    # The review state as a kit badge: reviewed in the success tone, a draft as a warning.
    reviewed = re.search(r'aria-labelledby="ov-metric-auftragswert">(.*?)</article>', metrics, re.S)
    assert reviewed is not None
    assert '<span class="pk-badge" data-pk-tone="success">' in reviewed.group(1)
    assert "geprüft" in reviewed.group(1)
    assert '<p class="pk-card-foot">Verantwortlich: Sie</p>' in reviewed.group(1)
    draft = re.search(r'aria-labelledby="ov-metric-anzahl">(.*?)</article>', metrics, re.S)
    assert draft is not None
    assert '<span class="pk-badge" data-pk-tone="warning">' in draft.group(1)
    assert "ungeprüft" in draft.group(1)
    # Another person is named by the identifier the audit rows carry.
    assert f'<p class="pk-card-foot">Verantwortlich: {BEN}</p>' in draft.group(1)


def test_the_overview_shows_only_the_own_analyses(client: TestClient, store: MemoryStore) -> None:
    _fill(store)
    analyses = _section(_shown(client, "/"), "ov-analyses")
    assert "Umsatz je Region" in analyses
    assert "Bens Blick" not in analyses


def test_an_empty_overview_shows_the_kit_empty_state_per_section(client: TestClient) -> None:
    main = _shown(client, "/")
    for name, sentence in (
        ("ov-datasets", "Noch ist kein Datensatz angelegt."),
        ("ov-metrics", "Noch ist keine Kennzahl angelegt."),
        ("ov-analyses", "Sie haben noch keine Auswertung gespeichert."),
    ):
        section = _section(main, name)
        assert '<div class="pk-empty" data-pk-state="empty" data-pk-compact>' in section, name
        assert sentence in section
        assert '<span class="pk-section-count"><data value="0">0</data>' in section
    assert 'href="/ask">Neue Frage</a>' in _section(main, "ov-analyses")


def test_the_places_of_the_overview_are_kit_list_rows(client: TestClient) -> None:
    places = _section(_shown(client, "/"), "ov-places")
    assert '<ul class="pk-list" aria-label="Ihre Bereiche in Data">' in places
    rows = re.findall(r'<a class="pk-list-link" href="([^"]+)">([^<]+)</a>', places)
    assert rows[:2] == [("/ask", "Neue Frage"), ("/projects", "Meine Vorhaben")]
    assert ("/reviews", "Prüfaufgaben") not in rows


def test_the_overview_follows_the_page_language(client: TestClient, store: MemoryStore) -> None:
    _fill(store)
    main = _shown(client, "/", "en")
    assert '<h2 id="ov-datasets">Datasets</h2>' in main
    assert '<p class="pk-card-foot">Responsible: you</p>' in main


# --- help, notices, states ---------------------------------------------------------------


def test_the_help_has_its_topics_as_cards_and_the_terms_as_a_kit_list(client: TestClient) -> None:
    main = _shown(client, "/help")
    assert main.lstrip().startswith('<p class="pk-lead">Diese Begriffe verwendet Data')
    topics = _section(main, "help-topics")
    assert '<h2 id="help-topics">Hilfethemen</h2>' in topics
    assert '<article class="pk-card" aria-labelledby="help-terms">' in topics
    assert '<h3 id="help-terms">Begriffe in Data</h3>' in topics
    terms = re.search(r'<dl class="pk-dl">(.*?)</dl>', topics, re.S)
    assert terms is not None
    first = load_glossary().by_id["datensatz"].lang("de")
    assert terms.group(1).startswith(f"<dt>{first.term}</dt><dd>{first.definition}</dd>")


def test_a_notice_is_the_kit_empty_state(client: TestClient) -> None:
    main = _shown(client, "/catalog")
    assert re.fullmatch(
        r'\s*<div class="pk-empty" data-pk-state="empty">\s*<svg class="pk-icon" data-pk-size="lg"'
        r'[^>]*data-pk-symbol="inbox">.*?</svg>\s*<p>Hier erscheinen die Datensätze und Kennzahlen,'
        r" sobald sie angelegt sind.</p>\s*</div>\s*",
        main,
        re.S,
    ), main


def test_a_state_page_has_the_kit_state_layout(client: TestClient) -> None:
    answer = client.get("/does-not-exist", headers=HTML)
    assert answer.status_code == 404
    main = _main(answer.text)
    assert re.fullmatch(
        r'\s*<div class="pk-state-page">\s*<p>[^<]+</p>\s*<p>[^<]+</p>\s*'
        r'<p data-pk-part="id">Kennung: <code>[0-9a-f-]{36}</code></p>\s*</div>\s*',
        main,
    ), main


@pytest.mark.parametrize("path", ["/", "/help", "/catalog", "/ask", "/projects"])
def test_every_rebuilt_page_passes_the_baseline(
    client: TestClient, store: MemoryStore, path: str
) -> None:
    _fill(store)
    page = client.get(path, headers=HTML).text
    title = re.search(r"<title>([^<]+)</title>", page)
    assert title is not None
    assert problems(page, lang="de", title=unescape(title.group(1))) == []


def test_no_cards_without_a_heading_order() -> None:
    """Card titles are h3 under an h2 of their section on every template that has one."""
    folder = Path(__file__).resolve().parents[1] / "src" / "papaia_data" / "ui" / "templates"
    for template in folder.rglob("*.html"):
        source = template.read_text("utf-8")
        if "pk.card(" in source or 'class="pk-card"' in source:
            assert "<h2" in source or "pk.section(" in source or "section_head(" in source, (
                template.name
            )
