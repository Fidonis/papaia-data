"""Data's interface in the kit frame (package `papaia_data.ui`, oberflaeche 6.2, RE-76).

Rendered on the server by the one service `data`: FastAPI routes, the kit's
Jinja2 shell and the texts of `i18n/`. There is no separate interface service.
"""

from __future__ import annotations

import base64
import hashlib

__all__ = ["csrf_token"]

_CSRF_LABEL = b"papaia-data/pk_csrf/1\x00"


def csrf_token(session_key: str) -> str:
    """The form token of a session: derived from its cookie, which no other site can read.

    The cookie is `HttpOnly` and holds 256 random bits, so the token cannot be
    guessed without it; it changes with every sign-in.
    """
    digest = hashlib.sha256(_CSRF_LABEL + session_key.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
