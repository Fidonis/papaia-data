"""Approved catalogue entries are bound to the approval hash (PLT-60, PLT-49).

The core writes `state` into the entry of an add-on at every start and stop, and
`azp` from its approvals of callers. Neither says what the entry offers, so
neither may lock an approved description or end a reading.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from papaia_kit.catalog import Entry, parse_services
from papaia_kit.catalog.canonical import content_hash
from papaia_kit.errors import ErrorClass
from source_double import entry, operation

from papaia_data.foreign import approval_hash, approved_entry
from papaia_data.sources.catalog import Source
from papaia_data.sources.errors import SourceError
from papaia_data.sources.gateway import Reading
from papaia_data.sources.mcp import ToolResult
from papaia_data.sources.results import Run

ADDRESS = "http://archive-mcp:8000/mcp"


def _raw(description: str = "Reads.", **extra: Any) -> dict[str, Any]:
    text = {"de": description, "en": description}
    return entry("archive", "mcp-archive", ADDRESS, [operation("find")], description=text, **extra)


# A stop of the add-on and an approval of a caller: nothing that was approved.
UNCHANGED_OFFER = [{"state": "stopped"}, {"state": "running"}, {"azp": ["papaia-data"]}]


def _entry(raw: dict[str, Any]) -> Entry:
    document = {
        "format": "papaia.platform-services/1",
        "generated_at": "2026-11-23T09:00:00Z",
        "addon_api": 12,
        "identity": {
            "issuer": "https://auth.example.invalid/realms/papaia",
            "token_endpoint_internal": "https://keycloak:8443/realms/papaia/token",
            "jwks_uri_internal": "https://keycloak:8443/realms/papaia/certs",
        },
        "services": [raw],
        "models": [],
    }
    return parse_services(json.dumps(document).encode()).entries["archive"]


@pytest.mark.parametrize("changed", UNCHANGED_OFFER)
def test_state_and_callers_leave_the_approval_hash(changed: dict[str, Any]) -> None:
    before, after = _raw(), _raw(**changed)
    assert before["content_hash"] != after["content_hash"]
    assert approval_hash(before) == approval_hash(after)


def test_the_approval_hash_is_the_entry_without_state_and_callers() -> None:
    raw = _raw(state="stopped", azp=["papaia-data"])
    without = {k: v for k, v in raw.items() if k not in ("state", "azp")}
    assert approval_hash(raw) == content_hash(without)
    # Read through the kit's reader, the entry gives the same value.
    assert approval_hash(_entry(raw).data) == approval_hash(raw)


@pytest.mark.parametrize(
    "changed",
    [{"version": "1.0.1"}, {"title": {"de": "Anders", "en": "Other"}}, {"audience": "mcp-other"}],
)
def test_a_change_of_what_the_entry_offers_changes_the_approval_hash(
    changed: dict[str, Any],
) -> None:
    assert approval_hash({**_raw(), **changed}) != approval_hash(_raw())


@pytest.mark.parametrize("changed", UNCHANGED_OFFER)
def test_an_approved_description_stays_usable(changed: dict[str, Any]) -> None:
    approved = approval_hash(_raw())
    current = _raw(**changed)
    assert approved_entry(current, approved) is current


def test_a_changed_description_is_locked() -> None:
    assert approved_entry(_raw("Reads. Delete!"), approval_hash(_raw())) is None


class _Gateway:
    """Answers each call from the next of the given catalog entries."""

    def __init__(self, *entries: Entry) -> None:
        self._entries = list(entries)

    def now(self) -> datetime:
        return datetime(2026, 11, 23, tzinfo=UTC)

    def read(self, caller: Any, entry_id: str, tool: str, arguments: dict[str, Any]) -> Reading:
        current = self._entries.pop(0)
        source = Source(entry_id, "mcp-archive", ADDRESS, current)
        return Reading(source, tool, ToolResult((), {"count": 1}, False))


def _run(*entries: Entry) -> Run:
    caller = SimpleNamespace(sub="anna", correlation_id="c-1")
    return Run(_Gateway(*entries), caller, "archive")  # type: ignore[arg-type]


@pytest.mark.parametrize("changed", UNCHANGED_OFFER)
def test_a_reading_goes_on_across_a_change_of_state_or_callers(changed: dict[str, Any]) -> None:
    first, second = _entry(_raw()), _entry(_raw(**changed))
    run = _run(first, second)
    run.read("find", {"page": 1})
    run.read("find", {"page": 2})
    # The provenance keeps naming the content hash of the entry it was read from.
    assert run.provenance().content_hash == first.content_hash


def test_a_reading_ends_when_what_the_entry_offers_changes() -> None:
    run = _run(_entry(_raw()), _entry(_raw("Reads and writes.")))
    run.read("find", {"page": 1})
    with pytest.raises(SourceError) as refused:
        run.read("find", {"page": 2})
    assert (refused.value.error_class, refused.value.reason) == (
        ErrorClass.CONFLICT,
        "source_changed_while_reading",
    )
