"""Every error class of the kit keeps its own meaning in a refused source call."""

from __future__ import annotations

import pytest
from papaia_kit.errors import ErrorClass

from papaia_data.sources import SourceError

CID = "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b"


@pytest.mark.parametrize(
    ("error_class", "code", "status", "result"),
    [
        (ErrorClass.UNAUTHENTICATED, "PK-AUTH-001", 401, "denied"),
        (ErrorClass.FORBIDDEN_OR_NOT_FOUND, "PK-ACCESS-001", 403, "denied"),
        (ErrorClass.INVALID_INPUT, "PK-INPUT-001", 422, "error"),
        (ErrorClass.CONFLICT, "PK-CONFLICT-001", 409, "error"),
        (ErrorClass.RATE_LIMITED, "PK-RATE-001", 429, "error"),
        (ErrorClass.UPSTREAM_UNAVAILABLE, "PK-UPSTREAM-001", 503, "error"),
        (ErrorClass.IDENTITY_REVOKED, "PK-IDENTITY-001", 401, "denied"),
        (ErrorClass.CLASS_EXCEEDED, "PK-CLASS-001", 403, "denied"),
        (ErrorClass.CONTRACT_MISMATCH, "PK-CONTRACT-001", 409, "error"),
        (ErrorClass.BUDGET_EXCEEDED, "PK-BUDGET-001", 429, "error"),
        (ErrorClass.INTERNAL_ERROR, "PK-INTERNAL-001", 500, "error"),
    ],
)
def test_each_class_keeps_its_code_and_status(
    error_class: ErrorClass, code: str, status: int, result: str
) -> None:
    refused = SourceError(error_class, "reason", CID)
    assert refused.error_class == error_class
    assert (refused.code, refused.status, refused.result) == (code, status, result)


def test_a_rate_limit_of_the_exchange_is_not_reported_as_a_changed_source() -> None:
    refused = SourceError("rate_limited", "exchange_rate_limited", CID)
    assert refused.error_class == ErrorClass.RATE_LIMITED
    assert refused.code != "PK-CONTRACT-001"


def test_an_unknown_class_is_an_internal_error() -> None:
    refused = SourceError("no_such_class", "exchange_odd", CID)
    assert (refused.error_class, refused.code, refused.status) == (
        ErrorClass.INTERNAL_ERROR,
        "PK-INTERNAL-001",
        500,
    )
