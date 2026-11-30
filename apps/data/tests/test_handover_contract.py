"""The handover object Data builds from an analysis version (DAT-17; d&a 1.11, D-04).

Every object is checked against the one authoritative schema file
`schemas/data-handover-1.json`, here with the validator of the schema itself.
The object is a versioned reference: identifiers and versions, no result rows,
no query text, no source address, no token (DAT-17-A2). A schema file or an
object of another contract version is refused.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from definitions_double import ANALYSIS, DATASET, METRIC, body
from jsonschema import Draft202012Validator, FormatChecker

from papaia_data.definitions.model import Version
from papaia_data.handover.contract import (
    CONTRACT,
    Contract,
    ContractError,
    NotHandedOver,
)

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_FILE = ROOT / "schemas" / "data-handover-1.json"
PUBLIC = "https://data.example.invalid"
KEY = "7d0c1f6e-2a4b-4c8d-9e1f-3a5b7c9d1e2f"
PERSON = "0b9c6f1e-3f4a-4c55-9a51-2d0f3e6a7b10"


def _version(kind: Any, object_id: str, content: dict[str, Any], **changes: Any) -> Version:
    values: dict[str, Any] = {
        "kind": kind,
        "id": object_id,
        "version": 1,
        "status": "entwurf",
        "responsible_sub": PERSON,
        "created_by": PERSON,
        "created_at": datetime(2026, 11, 23, tzinfo=UTC),
        "data_class": "internal",
        "content": copy.deepcopy(content),
    }
    values.update(changes)
    return Version(**values)


def _analysis(**content: Any) -> Version:
    return _version("analysis", "nach-region", body(ANALYSIS, **content), version=3)


def _metric(object_id: str = "auftragswert", **changes: Any) -> Version:
    content = body(METRIC, dataset=changes.pop("dataset", {"id": "auftraege", "version": 2}))
    return _version("metric", object_id, content, **changes)


@pytest.fixture(scope="module")
def contract() -> Contract:
    return Contract.from_file(SCHEMA_FILE)


@pytest.fixture(scope="module")
def schema() -> Draft202012Validator:
    document = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    return Draft202012Validator(document, format_checker=FormatChecker())


def _build(contract: Contract, analysis: Version, *metrics: Version) -> dict[str, Any]:
    return contract.build(analysis, list(metrics) or [_metric()], key=KEY, public_url=PUBLIC)


def test_object_is_valid_against_the_published_schema(
    contract: Contract, schema: Draft202012Validator
) -> None:
    document = _build(contract, _analysis())
    assert sorted(schema.iter_errors(document), key=str) == []
    assert document["contract_version"] == CONTRACT == "papaia.data-handover/1"


def test_object_is_a_versioned_reference_of_the_analysis(contract: Contract) -> None:
    document = _build(contract, _analysis())
    assert document == {
        "contract_version": CONTRACT,
        "idempotency_key": KEY,
        "title": "Auftragswert nach Region",
        "analysis": {"id": "nach-region", "version": 3},
        "dataset": {"id": "auftraege", "version": 2},
        "metrics": [{"id": "auftragswert", "version": 1}],
        "charts": [
            {
                "kind": "balken",
                "metric": {"id": "auftragswert", "version": 1},
                "dimensions": ["region"],
                "filters": [
                    {
                        "field": "region",
                        "op": "in",
                        "value": ["Nord", "Süd"],
                        "viewer_changeable": True,
                    }
                ],
            }
        ],
        "data_class": "internal",
        "review_status": "ungeprueft",
        # The way back: the analysis in Data in exactly this version.
        "return_url": f"{PUBLIC}/analyses/nach-region/versions/3",
    }


def test_object_carries_no_data_fields(contract: Contract) -> None:
    dataset = body(DATASET)
    text = json.dumps(_build(contract, _analysis()), ensure_ascii=False)
    # Nothing of the dataset's source: no catalog entry, operation, object,
    # field meaning or fixed filter, and nothing that looks like a result,
    # a query, a token or a credential (DAT-17-A2).
    for marker in (
        dataset["source"]["catalog_id"],
        dataset["source"]["content_hash"],
        dataset["selection"]["object"],
        "Auftragswert netto",
        "storniert",
        "rows",
        "query",
        "token",
        "credentials",
        "password",
        "fetch_url",
        "evidence_url",
        PERSON,
    ):
        assert marker not in text, marker


def test_one_chart_per_metric_with_the_analysis_chart_kind(contract: Contract) -> None:
    second = _metric("anzahl", version=4)
    analysis = _analysis(
        chart="linie",
        metrics=[{"id": "auftragswert", "version": 1}, {"id": "anzahl", "version": 4}],
    )
    document = _build(contract, analysis, _metric(), second)
    assert [c["metric"] for c in document["charts"]] == document["metrics"]
    assert {c["kind"] for c in document["charts"]} == {"linie"}


@pytest.mark.parametrize(
    ("operator", "value", "expected"),
    [("eq", "Nord", "eq"), ("ge", 10, "gte"), ("le", 2.5, "lte"), ("in", ["Nord"], "in")],
)
def test_filters_use_the_operators_of_the_contract(
    contract: Contract, operator: str, value: object, expected: str
) -> None:
    analysis = _analysis(filters=[{"field": "region", "op": operator, "value": value}])
    (chart,) = _build(contract, analysis)["charts"]
    assert chart["filters"] == [
        {"field": "region", "op": expected, "value": value, "viewer_changeable": False}
    ]


@pytest.mark.parametrize("operator", ["ne", "lt", "gt"])
def test_a_filter_the_contract_cannot_express_is_not_handed_over(
    contract: Contract, operator: str
) -> None:
    analysis = _analysis(filters=[{"field": "region", "op": operator, "value": "Nord"}])
    with pytest.raises(NotHandedOver) as refused:
        _build(contract, analysis)
    assert refused.value.reason == "filter_not_in_contract"


def test_metrics_of_two_datasets_are_not_handed_over(contract: Contract) -> None:
    other = _metric("anzahl", dataset={"id": "rechnungen", "version": 1})
    analysis = _analysis(
        metrics=[{"id": "auftragswert", "version": 1}, {"id": "anzahl", "version": 1}]
    )
    with pytest.raises(NotHandedOver) as refused:
        _build(contract, analysis, _metric(), other)
    assert refused.value.reason == "more_than_one_dataset"


def test_review_status_is_geprueft_only_when_every_metric_is(contract: Contract) -> None:
    reviewed = _metric(status="geprueft")
    assert _build(contract, _analysis(), reviewed)["review_status"] == "geprueft"
    for status in ("entwurf", "veraltet", "zurueckgezogen"):
        assert _build(contract, _analysis(), _metric(status=status))["review_status"] == (
            "ungeprueft"
        )


def test_data_class_is_the_class_of_the_analysis_version(contract: Contract) -> None:
    analysis = _version(
        "analysis", "nach-region", body(ANALYSIS), data_class="confidential", version=3
    )
    assert _build(contract, analysis)["data_class"] == "confidential"


def test_an_object_of_another_contract_version_is_refused(contract: Contract) -> None:
    document = _build(contract, _analysis())
    for foreign in ("papaia.data-handover/2", "papaia.data-handover/0", None):
        changed = {**document, "contract_version": foreign}
        with pytest.raises(ContractError) as refused:
            contract.check(changed)
        assert refused.value.reason == "foreign_contract_version"


def test_an_object_with_a_data_field_is_refused(contract: Contract) -> None:
    document = {**_build(contract, _analysis()), "rows": [[1, 2]]}
    with pytest.raises(ContractError) as refused:
        contract.check(document)
    assert refused.value.reason == "invalid_object"


def test_a_schema_file_of_another_contract_version_is_refused(tmp_path: Path) -> None:
    document = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    document["properties"]["contract_version"] = {"const": "papaia.data-handover/2"}
    foreign = tmp_path / "data-handover-2.json"
    foreign.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ContractError) as refused:
        Contract.from_file(foreign)
    assert refused.value.reason == "foreign_contract_version"


@pytest.mark.parametrize("content", [b"", b"[]", b"{", b'{"type": 5}'])
def test_an_unusable_schema_file_is_refused(tmp_path: Path, content: bytes) -> None:
    broken = tmp_path / "data-handover-1.json"
    broken.write_bytes(content)
    with pytest.raises(ContractError):
        Contract.from_file(broken)


def test_a_missing_schema_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ContractError) as refused:
        Contract.from_file(tmp_path / "missing.json")
    assert refused.value.reason == "schema_unreadable"
