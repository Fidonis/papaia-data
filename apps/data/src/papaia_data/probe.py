"""Health check command of the container: `python -m papaia_data.probe`.

Exits 0 when `/healthz` answers 200 with a body that follows the contract
(`ok` or `degraded`), 1 otherwise. Uses the standard library only, so the
check costs no more than one short process.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from http import HTTPStatus

URL = "http://127.0.0.1:8080/healthz"
_TIMEOUT = 3.0
_MAX_BODY = 1024


def check(url: str = URL) -> int:
    if not url.startswith("http://127.0.0.1:"):
        return 1
    try:
        with urllib.request.urlopen(url, timeout=_TIMEOUT) as response:  # noqa: S310 - fixed scheme
            code = response.status
            body = response.read(_MAX_BODY + 1)
    except (urllib.error.URLError, OSError):
        return 1
    if code != HTTPStatus.OK or len(body) > _MAX_BODY:
        return 1
    try:
        document = json.loads(body)
    except ValueError:
        return 1
    if not isinstance(document, dict) or set(document) != {"status"}:
        return 1
    return 0 if document["status"] in ("ok", "degraded") else 1


if __name__ == "__main__":
    sys.exit(check())
