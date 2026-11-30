"""The four-eyes setting as Data reads it from the platform catalog (E-18, Ä-52, Ä-53).

Data keeps no setting of its own: the value comes from `approvals.four_eyes`
of the catalog the core writes, read with the kit's reader and rule. Missing
or invalid catalogs count as "on" (fail closed).
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.catalog import ServicesReader

from papaia_data.approvals import FourEyes


def _write(path: Path, profile: str, four_eyes: str | None) -> Path:
    raw = (
        resources.files("papaia_kit")
        .joinpath("_data/contract/examples/platform-services.example.json")
        .read_text(encoding="utf-8")
    )
    data: dict[str, Any] = json.loads(raw)
    data["security_profile"] = profile
    if four_eyes is None:
        data.pop("approvals")
    else:
        data["approvals"] = {"four_eyes": four_eyes}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("profile", "four_eyes", "expected"),
    [
        ("standard", None, "off"),
        ("standard", "off", "off"),
        ("standard", "on", "on"),
        ("kritis", "on", "on"),
        # The schema refuses both: no valid catalog, so the rule fails closed.
        ("kritis", "off", "on"),
        ("standard", "aus", "on"),
    ],
)
def test_the_setting_follows_the_catalog(
    tmp_path: Path, profile: str, four_eyes: str | None, expected: str
) -> None:
    rule = FourEyes(ServicesReader(_write(tmp_path / "services.json", profile, four_eyes)).get)
    assert rule.setting() == expected


def test_without_a_catalog_four_eyes_are_on(tmp_path: Path) -> None:
    assert FourEyes(ServicesReader(tmp_path / "services.json").get).setting() == "on"
    assert FourEyes(lambda: None).setting() == "on"


def test_a_changed_catalog_is_read_without_a_restart(tmp_path: Path) -> None:
    now = [0.0]
    path = _write(tmp_path / "services.json", "standard", "off")
    rule = FourEyes(ServicesReader(path, clock=lambda: now[0]).get)
    assert rule.setting() == "off"
    _write(path, "standard", "on")
    # The kit's reader looks at the file again after at most 30 s (contract: 60 s).
    now[0] = 30.0
    assert rule.setting() == "on"


def test_the_decision_names_the_flag_or_the_code(tmp_path: Path) -> None:
    off = FourEyes(ServicesReader(_write(tmp_path / "off.json", "standard", "off")).get)
    on = FourEyes(ServicesReader(_write(tmp_path / "on.json", "standard", "on")).get)

    own = off.decide(submitter="anna", approver="anna")
    assert (own.allowed, own.self_approval, dict(own.audit_detail)) == (
        True,
        True,
        {"selbstfreigabe": True},
    )
    refused = on.decide(submitter="anna", approver="anna")
    assert (refused.allowed, refused.error_code) == (False, "PK-REVIEW-SELF")
    for rule in (on, off):
        second = rule.decide(submitter="anna", approver="rolf")
        assert (second.allowed, second.self_approval, dict(second.audit_detail)) == (
            True,
            False,
            {},
        )
