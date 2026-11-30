"""What Data declares for the personal area (`personal_settings:`, contract version 2).

The same mapping stands in the add-on manifest (`deploy/papaia-addon/papaia-app.yaml`);
`tests/test_me_declaration.py` keeps both equal and checks them against the
contract schema of the kit. Structure and defaults only, never values.

- One settings group `console`: the start page of Data's interface.
- Data categories: `projects` (projects with their question texts) the person
  deletes; own definitions stay, because versions are never deleted and others
  build on them. Definitions that a version of someone else's or one's own
  analysis or metric builds on are shown as "not deletable, because in use".
"""

from __future__ import annotations

from typing import Any, Final

MODULE: Final = "papaia-data"
BASE: Final = "/api/v1/me"
SUMMARY: Final = f"{BASE}/data/summary"
EXPORT: Final = f"{BASE}/data/export"
ERASE_PROJECTS: Final = f"{BASE}/data/projects/erase"
# Data class of everything the API answers about the person.
DATA_CLASS: Final = "personal"

_CONSOLE: Final[dict[str, Any]] = {
    "id": "console",
    "title": {"de": "Data-Oberfläche", "en": "Data interface"},
    "description": {
        "de": "Womit die Oberfläche von Data nach der Anmeldung beginnt.",
        "en": "What Data's interface opens with after sign-in.",
    },
    "data_class": DATA_CLASS,
    "settings": [
        {
            "key": "start_page",
            "type": "choice",
            "default": "projects",
            "options": [
                {"value": "projects", "title": {"de": "Meine Vorhaben", "en": "My projects"}},
                {
                    "value": "catalog",
                    "title": {"de": "Kennzahlenkatalog", "en": "Metric catalogue"},
                },
            ],
            "title": {"de": "Startseite", "en": "Start page"},
        }
    ],
}

DECLARATION: Final[dict[str, Any]] = {
    "api": 2,
    "module": MODULE,
    "title": {"de": "Data", "en": "Data"},
    "exposes": "data.me",
    "data": {
        "summary": SUMMARY,
        "export": EXPORT,
        "erasure": "self",
        "categories": [
            {"id": "projects", "erasure": "self", "erasure_endpoint": ERASE_PROJECTS},
            {"id": "definitions", "erasure": "none"},
            {"id": "used_definitions", "erasure": "none"},
        ],
    },
    "groups": [_CONSOLE],
}

GROUPS: Final[dict[str, dict[str, Any]]] = {g["id"]: g for g in DECLARATION["groups"]}

# Title, purpose and retention of each category in the summary (`summary_response`).
CATEGORY_TEXTS: Final[dict[str, dict[str, dict[str, str]]]] = {
    "projects": {
        "title": {"de": "Vorhaben", "en": "Projects"},
        "purpose": {
            "de": "Ihre Vorhaben mit den gestellten Fragen, damit Sie dort weitermachen können.",
            "en": "Your projects with the questions you asked, so that you can carry on.",
        },
        "retention": {
            "de": "Bis Sie die Vorhaben löschen.",
            "en": "Until you delete the projects.",
        },
    },
    "definitions": {
        "title": {"de": "Eigene Definitionen", "en": "Own definitions"},
        "purpose": {
            "de": "Datensätze, Kennzahlen und Auswertungen, für die Sie verantwortlich sind.",
            "en": "Datasets, metrics and analyses you are responsible for.",
        },
        "retention": {
            "de": "Versionen bleiben unverändert erhalten, damit Ergebnisse nachvollziehbar sind.",
            "en": "Versions are kept unchanged so that results can be traced.",
        },
    },
    "used_definitions": {
        "title": {"de": "Verwendete Definitionen", "en": "Definitions in use"},
        "purpose": {
            "de": "Ihre Definitionen, auf denen Kennzahlen oder Auswertungen aufbauen.",
            "en": "Your definitions that metrics or analyses build on.",
        },
        "retention": {
            "de": "Nicht löschbar, weil verwendet.",
            "en": "Cannot be deleted because they are in use.",
        },
    },
}
