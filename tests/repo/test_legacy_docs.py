"""Specification documents and ADRs describe the first release cut (DAT-34-A3, F-D19).

The former draft specification stays the target picture; the requirements
DAT-01 to DAT-40 are the measure of the first release. These tests keep the
ADR status, the requirement register, the decision log, README and status
file in step with that cut.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ADR_DIR = ROOT / "docs" / "adr"
REGISTER = ROOT / "docs" / "spec" / "anforderungen.md"
DECISIONS = ROOT / "docs" / "spec" / "ENTSCHEIDUNGEN.md"
STATUS = ROOT / "docs" / "spec" / "STATUS.md"
README = ROOT / "README.md"

VALID = {1, 3}
SUPERSEDED = {4: 22, 5: 21, 9: 21, 10: 20}
DEFERRED = {2, 6, 7, 8, 11, 12, 13, 14, 15, 16, 17, 18}
NEW = {
    19: ("Zuschnitt des ersten Release", set()),
    20: ("Quellen nur über den gemeinsamen Integrationsvertrag", {10}),
    21: ("Keine Ablage von Ergebnissen", {5, 9}),
    22: ("Übergabevertrag an Studio", {4}),
    23: ("Lieferform: ein Dienst und eine Datenbank", set()),
    24: ("Audit ohne Flow", set()),
    25: ("Abfragen aus Definitionen, zweifach geprüft", set()),
    26: ("Das Löschjournal bindet der Kern", set()),
    27: ("Modellschlüssel als Datei aus dem Einmaldienst", set()),
}
_STATUSES = {"Proposed", "Accepted", "Superseded", "Deferred"}

# Requirement families of the former draft specification and their counts.
FAMILIES = {
    "ML": 40,
    "AR": 28,
    "SE": 41,
    "DS": 16,
    "OP": 25,
    "OS": 24,
    "NF": 10,
    "TM": 14,
    "TS": 13,
}
_CELL = re.compile(r"^(?:zurückgestellt|DAT-(\d{2})(?:, DAT-(\d{2}))*)$")


def _adr_files() -> dict[int, Path]:
    files: dict[int, Path] = {}
    for path in sorted(ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md")):
        number = int(path.name[:4])
        if number:
            files[number] = path
    return files


def _front_matter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, f"{path.name}: no front matter"
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep and not line.startswith((" ", "-")):
            fields[key.strip()] = value.strip().strip('"')
    return fields


def _numbers(value: str) -> set[int]:
    return {int(n) for n in re.findall(r"\d{4}", value)}


def _body(path: Path) -> str:
    return path.read_text(encoding="utf-8").split("\n---\n", 1)[1]


def test_adr_set_is_complete() -> None:
    assert set(_adr_files()) == set(range(1, 28))


@pytest.mark.parametrize("number", sorted(range(1, 28)))
def test_adr_front_matter_is_consistent(number: int) -> None:
    path = _adr_files()[number]
    fields = _front_matter(path)
    assert fields["status"] in _STATUSES
    assert _numbers(fields["adr"]) == {number}
    assert f"# {number:04d}. " in _body(path)


@pytest.mark.parametrize("number", sorted(VALID))
def test_valid_adrs_stay_in_force(number: int) -> None:
    fields = _front_matter(_adr_files()[number])
    assert fields["status"] in {"Proposed", "Accepted"}
    assert fields["superseded_by"] == "null"


@pytest.mark.parametrize(("number", "successor"), sorted(SUPERSEDED.items()))
def test_superseded_adrs_name_their_successor(number: int, successor: int) -> None:
    path = _adr_files()[number]
    fields = _front_matter(path)
    assert fields["status"] == "Superseded"
    assert _numbers(fields["superseded_by"]) == {successor}
    assert f"Abgelöst durch ADR {successor:04d}" in _body(path)
    assert number in _numbers(_front_matter(_adr_files()[successor])["supersedes"])


@pytest.mark.parametrize("number", sorted(DEFERRED))
def test_deferred_adrs_point_at_the_release_cut(number: int) -> None:
    path = _adr_files()[number]
    fields = _front_matter(path)
    assert fields["status"] == "Deferred"
    assert fields["superseded_by"] == "null"
    assert "Zurückgestellt durch ADR 0019" in _body(path)


@pytest.mark.parametrize(("number", "expected"), sorted(NEW.items()))
def test_new_adrs_record_the_delivered_cut(number: int, expected: tuple[str, set[int]]) -> None:
    title, supersedes = expected
    path = _adr_files()[number]
    fields = _front_matter(path)
    assert fields["title"] == title
    assert fields["status"] == "Accepted"
    assert fields["superseded_by"] == "null"
    assert _numbers(fields["supersedes"]) == supersedes
    body = _body(path)
    for section in ("## Kontext", "## Entscheidung", "## Folgen", "## Bezüge"):
        assert section in body, f"{path.name}: section {section} missing"


def test_no_other_adr_claims_to_supersede() -> None:
    claimed = {
        n: _numbers(_front_matter(p)["supersedes"])
        for n, p in _adr_files().items()
        if _numbers(_front_matter(p)["supersedes"])
    }
    assert claimed == {n: s for n, (_, s) in NEW.items() if s}


def _register_rows() -> list[list[str]]:
    rows = []
    for line in REGISTER.read_text(encoding="utf-8").splitlines():
        if re.match(r"^\| (?:" + "|".join(FAMILIES) + r")-\d{2} \|", line):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    return rows


def test_register_lists_every_former_identifier_once() -> None:
    ids = [row[0] for row in _register_rows()]
    assert len(ids) == len(set(ids))
    expected = {f"{fam}-{n:02d}" for fam, count in FAMILIES.items() for n in range(1, count + 1)}
    assert set(ids) == expected


def test_register_tables_carry_the_first_release_column() -> None:
    headers = [
        line
        for line in REGISTER.read_text(encoding="utf-8").splitlines()
        if line.startswith("| Kennung |")
    ]
    assert len(headers) == len(FAMILIES)
    for header in headers:
        assert header.rstrip().endswith("| Erstes Release |")


def test_every_register_row_names_a_first_release_requirement_or_deferral() -> None:
    bad = []
    for row in _register_rows():
        cell = row[-1]
        match = _CELL.match(cell)
        numbers = [int(n) for n in re.findall(r"DAT-(\d{2})", cell)]
        if len(row) != 7 or not match or any(not 1 <= n <= 40 for n in numbers):
            bad.append(row[0])
    assert bad == []


def test_register_states_the_measure_of_the_release() -> None:
    head = REGISTER.read_text(encoding="utf-8").split("\n## ", 1)[0]
    assert "DAT-01 bis DAT-40" in head
    assert "zurückgestellt" in head


def test_decision_log_lists_every_adr_with_its_status() -> None:
    text = DECISIONS.read_text(encoding="utf-8")
    section = text.split("## Stand der ADRs", 1)
    assert len(section) == 2, "ENTSCHEIDUNGEN.md: section 'Stand der ADRs' missing"
    rows = {
        int(m.group(1)): m.group(2)
        for m in re.finditer(r"^\| (\d{4}) \| [^|]+ \| (\w+) \|", section[1], re.MULTILINE)
    }
    expected = {n: _front_matter(p)["status"] for n, p in _adr_files().items()}
    assert rows == expected


def test_readme_describes_the_first_release_not_m0() -> None:
    text = README.read_text(encoding="utf-8")
    assert "milestone M0" not in text
    assert "(from M1)" not in text
    assert "first release" in text
    assert re.search(r"spikes/`[^\n]*not delivered", text)


def test_status_file_describes_the_first_release_not_m0() -> None:
    text = STATUS.read_text(encoding="utf-8")
    head = text.split("\n## ", 1)[0]
    assert "erstes Release" in head
    assert not re.search(r"^\*\*Etappe:\*\* M0", text, re.MULTILINE)
    assert re.search(r"Spikes[^\n]*nicht ausgeliefert", text)
