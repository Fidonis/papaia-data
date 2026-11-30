"""The handover schema `papaia.data-handover/1` (DAT-17, RE-28, D-04, F-D11).

Data owns the schema: `schemas/data-handover-1.json` is the only authoritative
copy, Studio pins its digest. The object it describes is a versioned reference
without data: no result rows, no query text, no tokens, no credentials and no
addresses to fetch values from (DAT-17-A2). The digest is checked with the
`handover` suite of the kit against `schemas/data-handover-1.sha256`, the pin
that Studio and the bill of materials carry (DAT-17-A3).
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from papaia_kit.conformance import handover_digest, run_handover_suite
from papaia_kit.conformance.handover import HANDOVER_CONTRACT, load_pin_file

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "schemas" / "data-handover-1.json"
PIN = ROOT / "schemas" / "data-handover-1.sha256"
VECTORS = Path(__file__).resolve().parent / "vectors" / "data-handover-1.json"
MAKEFILE = ROOT / "Makefile"

# Field names that would carry data, query text, secrets, a person or a fetch
# address. None of them may be declared anywhere in the schema (DAT-17-A2).
FORBIDDEN_FIELDS = {
    "rows",
    "data",
    "values",
    "result",
    "query",
    "sql",
    "token",
    "access_token",
    "credentials",
    "password",
    "secret",
    "fetch_url",
    "evidence_url",
    "responsible",
}


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        assert key not in result, f"duplicate member {key}"
        result[key] = value
    return result


def _schema() -> dict[str, Any]:
    document = json.loads(SCHEMA.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    assert isinstance(document, dict)
    return document


def _vectors() -> dict[str, Any]:
    document = json.loads(VECTORS.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    assert isinstance(document, dict)
    return document


def _validator() -> Draft202012Validator:
    return Draft202012Validator(_schema(), format_checker=FormatChecker())


def _apply(base: dict[str, Any], vector: dict[str, Any]) -> dict[str, Any]:
    instance = copy.deepcopy(base)
    for path, value in vector.get("set", []):
        *parents, last = path
        target: Any = instance
        for key in parents:
            target = target[key]
        target[last] = value
    for path in vector.get("delete", []):
        *parents, last = path
        target = instance
        for key in parents:
            target = target[key]
        del target[last]
    return instance


def _cases(kind: str) -> list[Any]:
    vectors = _vectors()
    return [
        pytest.param(_apply(vectors["base"], vector), id=vector["name"]) for vector in vectors[kind]
    ]


def _subschemas(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _subschemas(value)
    elif isinstance(node, list):
        for item in node:
            yield from _subschemas(item)


def test_schema_is_a_strict_draft_2020_12_schema_of_the_contract() -> None:
    schema = _schema()
    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "https://schemas.papaia.dev/data-handover-1.json"
    assert schema["properties"]["contract_version"] == {"const": HANDOVER_CONTRACT}
    assert set(schema["required"]) == set(schema["properties"])


def test_schema_names_the_fields_of_the_specification() -> None:
    assert set(_schema()["properties"]) == {
        "contract_version",
        "idempotency_key",
        "title",
        "analysis",
        "dataset",
        "metrics",
        "charts",
        "data_class",
        "review_status",
        "return_url",
    }


def test_every_object_in_the_schema_is_closed() -> None:
    objects = [s for s in _subschemas(_schema()) if s.get("type") == "object"]
    assert len(objects) >= 4
    for subschema in objects:
        assert subschema.get("additionalProperties") is False, subschema


def test_schema_declares_no_field_for_data_queries_secrets_or_persons() -> None:
    declared = {
        name
        for subschema in _subschemas(_schema())
        if isinstance(subschema.get("properties"), dict)
        for name in subschema["properties"]
    }
    assert not declared & FORBIDDEN_FIELDS, sorted(declared & FORBIDDEN_FIELDS)


def test_data_classes_are_the_platform_classes() -> None:
    assert _schema()["$defs"]["DataClass"]["enum"] == [
        "public",
        "internal",
        "partner_contact",
        "personal",
        "employee",
        "confidential",
        "special",
        "professional_secret",
    ]


def test_vectors_cover_valid_and_invalid_objects() -> None:
    vectors = _vectors()
    assert vectors["contract"] == HANDOVER_CONTRACT
    names = [v["name"] for v in vectors["valid"] + vectors["invalid"]]
    assert len(names) == len(set(names))
    assert len(vectors["valid"]) >= 5
    assert len(vectors["invalid"]) >= 20


@pytest.mark.parametrize("instance", _cases("valid"))
def test_valid_vector_is_accepted(instance: dict[str, Any]) -> None:
    errors = [e.message for e in _validator().iter_errors(instance)]
    assert errors == []


@pytest.mark.parametrize("instance", _cases("invalid"))
def test_invalid_vector_is_rejected(instance: dict[str, Any]) -> None:
    assert not _validator().is_valid(instance)


def test_pin_holds_the_digest_of_the_schema() -> None:
    assert load_pin_file(PIN) == handover_digest(_schema())


def test_kit_handover_suite_passes_for_the_schema_and_its_pin() -> None:
    result = run_handover_suite(SCHEMA, pins=[(PIN.name, load_pin_file(PIN))])
    assert [(c.name, c.failures) for c in result.cases] == [("schema", ()), ("pin", ())]
    assert result.ok
    assert dict(result.properties)["digest"] == load_pin_file(PIN)


def test_kit_handover_suite_ignores_formatting(tmp_path: Path) -> None:
    copy_path = tmp_path / SCHEMA.name
    copy_path.write_text(json.dumps(_schema(), indent=1, sort_keys=True), encoding="utf-8")
    assert run_handover_suite(copy_path, pins=[(PIN.name, load_pin_file(PIN))]).ok


def test_kit_handover_suite_fails_for_a_changed_copy(tmp_path: Path) -> None:
    changed = _schema()
    changed["properties"]["rows"] = {"type": "array"}
    copy_path = tmp_path / SCHEMA.name
    copy_path.write_text(json.dumps(changed), encoding="utf-8")
    result = run_handover_suite(copy_path, pins=[(PIN.name, load_pin_file(PIN))])
    assert not result.ok
    assert [c.name for c in result.failed] == ["pin"]


def test_kit_handover_suite_fails_for_an_open_copy(tmp_path: Path) -> None:
    opened = _schema()
    opened["additionalProperties"] = True
    copy_path = tmp_path / SCHEMA.name
    copy_path.write_text(json.dumps(opened), encoding="utf-8")
    result = run_handover_suite(copy_path, pins=[(PIN.name, load_pin_file(PIN))])
    assert [c.name for c in result.failed] == ["schema", "pin"]


def test_pin_file_is_one_digest_line() -> None:
    raw = PIN.read_bytes()
    assert re.fullmatch(rb"sha256:[0-9a-f]{64}\n", raw)


def test_make_target_runs_the_kit_suite_over_the_schema_and_its_pin() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    recipe = re.search(r"^check-handover:.*\n((?:\t.*\n)+)", text, re.MULTILINE)
    assert recipe, "Makefile has no check-handover target"
    assert (
        "conformance handover schemas/data-handover-1.json "
        "--pin-file schemas/data-handover-1.sha256"
    ) in recipe.group(1)
    ci = re.search(r"^ci:(.*)$", text, re.MULTILINE)
    assert ci
    assert "check-handover" in ci.group(1).split()
