"""States and messages of Data's pages after the kit (oberflaeche 2.4, 3.5; PLT-73, PLT-76).

Data writes none of these texts itself; they come from the kit's message
files in the person's language:

- "Kein Zugang" (403) and "Nicht gefunden oder nicht erlaubt" (404): title
  and two sentences of `states.{de,en}.yaml`, the contact point from
  `branding.contact` of the platform catalog (PLT-82), and the line
  "Kennung: <correlation id>" (pattern 8, states `no_access`, `not_found`);
- an error message (pattern 8, state `default`): what happened with the
  consequence sentence of the kit's closed list (RE-70), what to do, and the
  reference line, all from `codes.{de,en}.yaml` by module code. The copy button
  of part 3 is optional in the kit's macro and is left out: the vendored kit
  has no script for it and Data ships none.

The functions return the content of `main`; the routes put it in the frame.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from markupsafe import Markup
from papaia_kit.catalog import Catalog
from papaia_kit.errors import class_for_code, display_text
from papaia_kit.errors import load_catalog as load_codes
from papaia_kit.ui.glossary import load_glossary
from papaia_kit.ui.messages import MessageError, no_access_texts, text

from papaia_data.ui.templating import render

MODULE_ID: Final = "data"
MAX_CONTACT: Final = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class State:
    """Title and content of one state page."""

    title: str
    content: Markup


def _render(name: str, **values: object) -> Markup:
    return render(name, **values)


def module_name(lang: str, module: str = MODULE_ID) -> str:
    """The display name of a module (Data by default) in `lang`, from the glossary (E-14)."""
    return str(load_glossary().fixed.modules[module][lang])


def contact_of(catalog: Catalog | None) -> str | None:
    """Name of the installation's contact point (`branding.contact.name`), if usable."""
    branding = catalog.branding if catalog is not None else None
    contact = (branding or {}).get("contact")
    name = contact.get("name") if isinstance(contact, Mapping) else None
    if not isinstance(name, str):
        return None
    name = name.strip()
    if not 0 < len(name) <= MAX_CONTACT or _CONTROL.search(name):
        return None
    return name


def reference(lang: str, correlation_id: str) -> tuple[str, str]:
    """Label and value of part 3: "Kennung" / "Reference" and the correlation id."""
    return load_codes().reference_label[lang], correlation_id


def no_access(lang: str, catalog: Catalog | None, correlation_id: str) -> State:
    """The page "Kein Zugang" (403, PLT-82)."""
    module = module_name(lang)
    try:
        title, sentence, todo = no_access_texts(lang, module=module, contact=contact_of(catalog))
    except MessageError:
        # A contact the kit refuses (length, characters) counts as not set.
        title, sentence, todo = no_access_texts(lang, module=module, contact=None)
    label, value = reference(lang, correlation_id)
    content = _render("state", sentences=(sentence, todo), label=label, reference=value)
    return State(title, content)


def not_found(lang: str, correlation_id: str) -> State:
    """The page "Nicht gefunden oder nicht erlaubt" (404), without anything of the object."""
    sentences = (text("states", lang, "not_found.text"), text("states", lang, "not_found.todo"))
    label, value = reference(lang, correlation_id)
    content = _render("state", sentences=sentences, label=label, reference=value)
    return State(text("states", lang, "not_found.title"), content)


def error(lang: str, code: str, correlation_id: str, catalog: Catalog | None) -> State:
    """An error message after pattern 8 for a module code, titled by its class."""
    contact = contact_of(catalog)
    message = display_text(
        code,
        correlation_id=correlation_id,
        lang=lang,
        params={"contact": contact} if contact else None,
    )
    label, value = reference(lang, correlation_id)
    content = _render(
        "error",
        what=message.what,
        consequence=message.consequence,
        todo=message.todo,
        label=label,
        reference=value,
    )
    return State(load_codes().titles[lang][class_for_code(code)], content)
