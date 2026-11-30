"""Texts of Data's interface and the language of a page.

The catalogs `i18n/export/{de,en}.json` are the one source of every text the
interface shows besides the kit's own frame texts. They have the format of the
kit's word check (`{key, text, kind}`), so CI reads the same files the pages
render from (`papaia-kit words check`, PLT-27). `i18n/glossary-map.yaml`
names the keys of the glossary's mandatory places.

Language (oberflaeche 3.3): the setting `de` or `en` from the shared display
cookie wins; `browser` or no setting takes the best of `Accept-Language`,
German by default.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Final

LANGUAGES: Final = ("de", "en")
DEFAULT_LANGUAGE: Final = "de"
I18N_DIR: Final = Path(__file__).resolve().parent / "i18n"
CATALOG_DIR: Final = I18N_DIR / "export"
MAP_FILE: Final = I18N_DIR / "glossary-map.yaml"
MAX_ACCEPT_LANGUAGE: Final = 512
_RANGE = re.compile(
    r"\s*([A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})*|\*)\s*(?:;\s*q\s*=\s*([0-9.]{1,5}))?\s*"
)


@cache
def load_catalog(lang: str) -> Mapping[str, str]:
    """Key to text of one language; ValueError for an unknown language."""
    if lang not in LANGUAGES:
        raise ValueError(f"unsupported language {lang!r}")
    entries = json.loads((CATALOG_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    return {entry["key"]: entry["text"] for entry in entries}


def text(lang: str, key: str) -> str:
    """The text of `key`; KeyError for a key that is not in the catalog."""
    return load_catalog(lang)[key]


def browser_language(header: str | None) -> str:
    """The best supported language of an `Accept-Language` header, German by default."""
    best, best_q = DEFAULT_LANGUAGE, 0.0
    for item in (header or "")[:MAX_ACCEPT_LANGUAGE].split(","):
        match = _RANGE.fullmatch(item)
        if match is None:
            continue
        primary = match.group(1).split("-")[0].lower()
        try:
            q = float(match.group(2)) if match.group(2) else 1.0
        except ValueError:
            continue
        if primary in LANGUAGES and q > best_q:
            best, best_q = primary, q
    return best
