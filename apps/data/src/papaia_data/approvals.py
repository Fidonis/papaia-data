"""The four-eyes rule of the installation, read from the platform catalog (E-18; d&a 1.4).

- The core publishes one setting `approvals.four_eyes` (`on`/`off`, default
  `off`) in `platform/services.json`; Data reads it with the kit's catalog
  reader and keeps no setting of its own (no variable, no database flag).
- Profile `kritis` is always `on`. Fail closed: no catalog, or none that the
  kit's reader accepted, counts as `on`.
- The reader looks at the file at most every 30 s, so a change reaches Data
  within 60 s without a restart; an invalid new file keeps the last valid one.
- The rule decides the person only; the reviewer role is the rights check of
  the route.
"""

from __future__ import annotations

from collections.abc import Callable

from papaia_kit.catalog import Catalog, ReviewDecision, four_eyes_setting, review_decision
from papaia_kit.catalog import FourEyes as Setting

__all__ = ["FourEyes"]


class FourEyes:
    """Whether a review of one's own version is refused or flagged."""

    def __init__(self, catalog: Callable[[], Catalog | None]) -> None:
        """`catalog` returns the last valid catalog, as `ServicesReader.get` of the kit does."""
        self._catalog = catalog

    def setting(self) -> Setting:
        """`on` or `off` as in effect for the installation."""
        return four_eyes_setting(self._catalog())

    def decide(self, *, submitter: str, approver: str) -> ReviewDecision:
        """The kit's person rule for a review of `submitter`'s version by `approver`."""
        return review_decision(self._catalog(), submitter=submitter, approver=approver)
