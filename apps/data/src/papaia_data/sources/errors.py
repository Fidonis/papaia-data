"""Refusals of a source call, as classes of the shared error envelope (d&a 1.5 no. 5)."""

from __future__ import annotations

from typing import Final

from papaia_kit.errors import (
    CLASSES,
    DisplayText,
    ErrorClass,
    display_text,
    normalize_correlation_id,
)

# The kit's code of every class (contract/errors.yaml) until the module's own
# codes join the kit's code list; the reason word tells the cases apart in the
# log. Every class keeps its own code, so a rate limit of the exchange is never
# shown as a changed source.
CODES: Final = {
    ErrorClass.UNAUTHENTICATED: "PK-AUTH-001",
    ErrorClass.FORBIDDEN_OR_NOT_FOUND: "PK-ACCESS-001",
    ErrorClass.INVALID_INPUT: "PK-INPUT-001",
    ErrorClass.CONFLICT: "PK-CONFLICT-001",
    ErrorClass.RATE_LIMITED: "PK-RATE-001",
    ErrorClass.UPSTREAM_UNAVAILABLE: "PK-UPSTREAM-001",
    ErrorClass.IDENTITY_REVOKED: "PK-IDENTITY-001",
    ErrorClass.CLASS_EXCEEDED: "PK-CLASS-001",
    ErrorClass.CONTRACT_MISMATCH: "PK-CONTRACT-001",
    ErrorClass.BUDGET_EXCEEDED: "PK-BUDGET-001",
    ErrorClass.INTERNAL_ERROR: "PK-INTERNAL-001",
}
# Results of the audit row: a refusal of a right, or a failure.
DENIED: Final = frozenset(
    {
        ErrorClass.UNAUTHENTICATED,
        ErrorClass.FORBIDDEN_OR_NOT_FOUND,
        ErrorClass.IDENTITY_REVOKED,
        ErrorClass.CLASS_EXCEEDED,
    }
)


def _known(error_class: ErrorClass | str) -> ErrorClass:
    """The class itself; a class the kit does not know is an internal error."""
    try:
        return ErrorClass(error_class)
    except ValueError:
        return ErrorClass.INTERNAL_ERROR


class SourceError(Exception):
    """A source call that gave no result; carries no token and no content.

    "Not there" and "not allowed" are one class (`forbidden_or_not_found`),
    answered with 403 and never with a 5xx (DAT-06-A3).
    """

    def __init__(
        self,
        error_class: ErrorClass | str,
        reason: str,
        correlation_id: str,
        *,
        retry_after: int | None = None,
        code: str | None = None,
    ) -> None:
        self.error_class = _known(error_class)
        self.reason = reason
        self.correlation_id = correlation_id
        # Seconds after which a retry can succeed (`Retry-After` of a 429).
        self.retry_after = retry_after
        # A module code (the query guard's) where one names the case; the
        # class's kit code otherwise.
        self.code = code or CODES[self.error_class]
        statuses = CLASSES[self.error_class].statuses
        self.status = 403 if 403 in statuses else statuses[0]  # noqa: PLR2004 - HTTP status
        self.result = "denied" if self.error_class in DENIED else "error"
        # The evidence of a reading that was refused after it was recorded
        # (an incomplete result, DAT-04-A4); shown with the refusal.
        self.evidence_id: str | None = None
        super().__init__(f"source call refused: {self.error_class} ({reason})")

    def display(self, lang: str = "de") -> DisplayText:
        """The message for a person: the kit's fixed texts of the class, never a source's text.

        "Not there" and "not allowed" read alike (DAT-12-A4); the reference
        names the correlation id. A module code (the query guard's) has no
        text of its own in the kit; its class's text is shown.
        """
        cid = normalize_correlation_id(self.correlation_id)
        return display_text(CODES[self.error_class], correlation_id=cid, lang=lang)
