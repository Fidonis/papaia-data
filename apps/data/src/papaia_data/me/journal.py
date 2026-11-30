"""Data's erasure journal (sicherheit 4.9; RE-06, PLT-66).

Every deletion the person makes in the personal area writes one line per
deleted object through the writer of the kit (`papaia_kit.erasure`) to
`<backup target>/erasure-journal/papaia-data.jsonl`, with a local copy, before
the deletion commits. A line names the object (`project:<id>`) and the HMAC of
the person (`subject_ref`), never the question text. The store keeps the last
`seq` in `data.erasure_applied`, in the transaction of the deletion; after a
restore the core's `erasure-replay` applies the lines after it again.

Configuration (all three or none): `DATA_ERASURE_KEY_FILE` (installation key
`erasure-hmac`), `DATA_ERASURE_TARGET_DIR`, `DATA_ERASURE_LOCAL_DIR`; optional
`DATA_ERASURE_MIRROR_DIR`. Without them (standalone, without the core's
backup) nothing is written and the deletion runs alone.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final, Protocol

from papaia_kit.erasure import ErasureJournal, ErasureKey, Kind

from papaia_data.audit import log_trail
from papaia_data.authz import WRITER
from papaia_data.config import Settings

__all__ = ["JOURNAL_MODULE", "Journal", "KitJournal", "from_settings", "project_ref"]

JOURNAL_MODULE: Final = "papaia-data"
REASON: Final = "user_request"
_PROJECT_ID = re.compile(r"[a-z0-9-]{1,64}")


class Journal(Protocol):
    """Writes one entry before a deletion; returns its `seq`. Raises when it cannot write."""

    def record_erase(self, object_ref: str, sub: str, correlation_id: str) -> int: ...


def project_ref(project_id: str) -> str:
    if not _PROJECT_ID.fullmatch(project_id):
        raise ValueError("not a project id")
    return f"project:{project_id}"


class KitJournal:
    """The kit writer; its audit rows go to Data's audit sink."""

    def __init__(self, journal: ErasureJournal) -> None:
        self._journal = journal

    @property
    def kit(self) -> ErasureJournal:
        """The kit's journal itself, for the start check and the replay (`papaia_data.erasure`)."""
        return self._journal

    def record_erase(self, object_ref: str, sub: str, correlation_id: str) -> int:
        entry = self._journal.record(
            Kind.ERASE,
            object_ref=object_ref,
            sub=sub,
            reason=REASON,
            correlation_id=correlation_id,
        )
        return entry.seq


def from_settings(settings: Settings) -> KitJournal | None:
    """The journal of the service; None standalone. OSError/ValueError: key not usable."""
    if settings.erasure_key_file is None:
        return None
    assert settings.erasure_target_dir is not None  # noqa: S101 - Settings requires all three
    assert settings.erasure_local_dir is not None  # noqa: S101
    mirror = settings.erasure_mirror_dir
    return KitJournal(
        ErasureJournal(
            JOURNAL_MODULE,
            key=ErasureKey.from_file(Path(settings.erasure_key_file)),
            target_dir=Path(settings.erasure_target_dir),
            local_dir=Path(settings.erasure_local_dir),
            mirror_dir=None if mirror is None else Path(mirror),
            audit=log_trail().sink,
            writer=WRITER,
        )
    )
