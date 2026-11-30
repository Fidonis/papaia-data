"""Every writing action of Data carries one class of PLT-72 (PLT-59-A1, UXA-B08).

`apps/data/write-actions.json` lists each operation with effect `write`,
`send` or `delete` once, with one of the classes "umkehrbar", "endgueltig"
or "wirkt_auf_andere" and the reason. No writing action is unclassified.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from papaia_kit.authz import Effect

from papaia_data.authz import RULES

FILE = Path(__file__).resolve().parents[1] / "write-actions.json"
CLASSES = {"umkehrbar", "endgueltig", "wirkt_auf_andere"}


def _actions() -> dict[str, Any]:
    document = json.loads(FILE.read_text(encoding="utf-8"))
    assert document["format"] == "papaia-data.write-actions/1"
    names = [action["operation"] for action in document["actions"]]
    assert len(names) == len(set(names))
    return {action["operation"]: action for action in document["actions"]}


def test_every_writing_route_is_classified_once() -> None:
    writing = {rule.operation for rule in RULES if rule.effect is not Effect.READ}
    assert set(_actions()) == writing


def test_every_class_is_known_and_explained() -> None:
    for action in _actions().values():
        assert set(action) == {"operation", "class", "reason"}
        assert action["class"] in CLASSES
        assert 10 <= len(action["reason"]) <= 300  # noqa: PLR2004


def test_the_proof_report_is_final() -> None:
    # Data cannot take a document back out of the archive (d&a 1.13).
    assert _actions()["archive_analysis"]["class"] == "endgueltig"
