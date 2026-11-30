"""The one Jinja2 environment of Data's pages (interface spec 3.6, 3.7; PLT-83).

The kit's shell environment (autoescape on, the kit's frame templates) with
Data's own templates first and, through `papaia_kit.ui.extend_environment`, the
macros of the kit's patterns and components after them:
`{% import "pk/components.html" as pk with context %}`. Symbols of the macros
point at the sprite Data serves from the vendored kit, so no page needs a copy
of a kit file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import papaia_kit
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup
from papaia_kit.ui import extend_environment, shell_environment

TEMPLATE_DIR: Final = Path(__file__).resolve().parent / "templates"
SPRITE: Final = f"/_kit/{papaia_kit.__version__}/icons/sprite.svg"

_FIELD_NAME: Final = re.compile(r"[a-z][a-z_]{0,31}")
_MAX_LENGTH: Final = 100_000
_MAX_ROWS: Final = 20


def _plain_int(value: object, most: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= most


def limited(field: Markup, name: object, maxlength: object, rows: object = None) -> Markup:
    """The kit field `field` with the server's limit on its control `name`.

    The kit's field macro takes no length; the browser should stop where the
    server refuses (PLT-61-A9), so `maxlength` (and `rows` for a text area) go
    on the one control named `name`. Anything else is a template error.
    """
    if not isinstance(name, str) or not _FIELD_NAME.fullmatch(name):
        raise ValueError("field name must be a plain lower-case name")
    if not _plain_int(maxlength, _MAX_LENGTH):
        raise ValueError(f"maxlength must be between 1 and {_MAX_LENGTH}")
    if rows is not None and not _plain_int(rows, _MAX_ROWS):
        raise ValueError(f"rows must be between 1 and {_MAX_ROWS}")
    html = str(field)
    controls = re.findall(rf'<(input|textarea) [^>]*name="{name}"', html)
    if len(controls) != 1:
        raise ValueError(f"exactly one control named {name} expected, found {len(controls)}")
    if rows is not None and controls[0] != "textarea":
        raise ValueError("rows apply to a text area only")
    extra = f' maxlength="{maxlength}"' + ("" if rows is None else f' rows="{rows}"')
    marked = f'name="{name}"'
    return Markup(html.replace(marked, marked + extra, 1))  # noqa: S704 - validated ints and name only


templates: Final[Environment] = shell_environment(FileSystemLoader(TEMPLATE_DIR))
extend_environment(templates, sprite=SPRITE)
templates.filters["limited"] = limited


def render(name: str, **values: object) -> Markup:
    """The content of template `data/<name>.html`; every value is escaped."""
    return Markup(templates.get_template(f"data/{name}.html").render(**values))  # noqa: S704 - autoescaped template
