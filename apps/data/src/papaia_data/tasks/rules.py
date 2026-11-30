"""Who receives a metric request, and the checks of its fields (d&a 1.16, RE-53).

Recipient of a request about an existing metric: the metric's responsible
person. Otherwise the dataset's responsible person while they hold
`data-author`, and every `data-admin` as the fallback: Data cannot list who
holds a role, so it cannot tell whether the responsible person still writes
metrics, and an administrator always sees the request. The requester never
receives their own request. Roles are those of the verified token or
session; the decision runs on the server for every list and every write.
"""

from __future__ import annotations

import re
import secrets
from typing import Final

from papaia_data.authz import Caller
from papaia_data.tasks.store import MetricRequest

__all__ = [
    "MAX_LINE",
    "is_recipient",
    "line",
    "new_request_id",
    "valid_request_id",
]

MAX_LINE: Final = 200
_REQUEST_ID: Final = re.compile(r"req-[0-9a-f]{16}")
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]+")
_WRITERS: Final = frozenset({"data-author", "data-admin"})


def new_request_id() -> str:
    return f"req-{secrets.token_hex(8)}"


def valid_request_id(value: object) -> str | None:
    """The id when `value` has the form of a request id, else None."""
    if isinstance(value, str) and _REQUEST_ID.fullmatch(value):
        return value
    return None


def is_recipient(request: MetricRequest, caller: Caller) -> bool:
    if caller.sub == request.requester_sub:
        return False
    if request.metric_id is not None:
        return caller.sub == request.metric_responsible and bool(caller.roles & _WRITERS)
    if caller.sub == request.dataset_responsible and "data-author" in caller.roles:
        return True
    return "data-admin" in caller.roles


def line(text: str, limit: int = MAX_LINE) -> str:
    """One line for a title or a name: control characters as spaces, cut with an ellipsis."""
    flat = " ".join(_CONTROL.sub(" ", text).split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"
