"""Synthetic demo data of the test stack (F-D18; OPS-24 needs objects to list).

The generator writes the SQL Server schema, seed and grants, the archive
documents and the collection entries with a fixed seed, so every expected value
in a test is fixed. The committed manifest pins the digests; a change of the
generator that changes the data shows up here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import demo_data as dd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_STACK = REPO_ROOT / "deploy" / "compose" / "test"


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("demo")
    dd.generate(out)
    return out


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


def _seed(out: Path) -> str:
    return (out / "sqlserver" / "seed.sql").read_text(encoding="utf-8")


def _table(out: Path, name: str) -> list[tuple[str, ...]]:
    return dd.read_tsv((out / "sqlserver" / "data" / f"{name}.tsv").read_bytes())


def _text(path: Path) -> str:
    if path.suffix == ".tsv":
        return "\n".join("\t".join(row) for row in dd.read_tsv(path.read_bytes()))
    return path.read_text("utf-8")


# --- fixed seed, idempotent --------------------------------------------------------


def test_generation_is_deterministic(generated: Path, tmp_path: Path) -> None:
    dd.generate(tmp_path)
    assert _tree(tmp_path) == _tree(generated)


def test_generating_again_into_the_same_folder_changes_nothing(tmp_path: Path) -> None:
    first = dd.generate(tmp_path)
    for stale in ("archiv/seed/9999-stale.txt", "sqlserver/data/vertrieb.Alt.tsv"):
        (tmp_path / stale).write_text("left over\n", encoding="utf-8")
    before = _tree(tmp_path)
    assert dd.generate(tmp_path) == first
    after = _tree(tmp_path)
    # A file the generator does not write is removed; everything else is equal.
    assert set(before) - set(after) == {
        "archiv/seed/9999-stale.txt",
        "sqlserver/data/vertrieb.Alt.tsv",
    }
    assert {k: v for k, v in before.items() if k in after} == after


def test_committed_manifest_and_files_match_the_generator(generated: Path) -> None:
    manifest = dd.manifest(generated)
    assert (TEST_STACK / dd.MANIFEST).read_text(encoding="utf-8") == dd.render_manifest(manifest)
    for committed in dd.COMMITTED:
        assert (TEST_STACK / committed).read_bytes() == (generated / committed).read_bytes()
    assert dd.main(["check", "--out", str(generated)]) == 0


def test_check_reports_drift(generated: Path, tmp_path: Path) -> None:
    dd.generate(tmp_path)
    (tmp_path / "sammlung" / "seed.jsonl").write_text("{}\n", encoding="utf-8")
    assert dd.main(["check", "--out", str(tmp_path)]) == 1


def test_seed_runs_once_and_refuses_a_foreign_seed(generated: Path) -> None:
    # Fixed text: no SQL is assembled from generated values; the rows are data files.
    seed = _seed(generated)
    assert seed == dd.SEED_SQL
    # The guard: other data stops, the same data is a no-op, else one transaction.
    assert seed.index("THROW 50001") < seed.index("IF NOT EXISTS (SELECT 1 FROM demo.SeedStand)")
    assert seed.count("BEGIN TRANSACTION;") == seed.count("COMMIT TRANSACTION;") == 1
    transaction = seed.split("BEGIN TRANSACTION;")[1].split("COMMIT TRANSACTION;")[0]
    for table in dd.TABLES:
        assert f"BULK INSERT {table} FROM '$(SEED_DIR)/{table}.tsv'" in transaction
    assert "INSERT INTO demo.SeedStand (Digest, Startwert) SELECT" in transaction
    assert "DELETE" not in seed and "TRUNCATE" not in seed
    assert re.findall(r"DROP \w+ [#\w.]+", seed) == ["DROP TABLE #stand"]
    # The only sqlcmd variable is the folder; the seed carries no password.
    assert set(re.findall(r"\$\((\w+)\)", seed)) == {"SEED_DIR"}
    ((digest, start),) = _table(generated, "demo.SeedStand")
    assert re.fullmatch(r"[0-9a-f]{64}", digest) and start == str(dd.SEED)


def test_data_files_are_what_bulk_insert_widechar_reads(generated: Path) -> None:
    columns = {
        "vertrieb.Regionen": 1,
        "vertrieb.Kunden": 5,
        "vertrieb.Auftraege": 6,
        "vertrieb.Kontakte": 5,
        "personal.Gehaelter": 3,
    }
    for table, width in columns.items():
        data = (generated / "sqlserver" / "data" / f"{table}.tsv").read_bytes()
        assert data.startswith(b"\xff\xfe") and data.endswith("\r\n".encode("utf-16-le"))
        assert {len(row) for row in dd.read_tsv(data)} == {width}
    with pytest.raises(dd.DemoDataError):
        dd.read_tsv(b"1\t2\r\n")


def test_schema_creates_only_what_is_missing() -> None:
    schema = (TEST_STACK / "sqlserver" / "schema.sql").read_text(encoding="utf-8")
    creates = re.findall(r"^\s*(?:IF .+\n\s*)?CREATE TABLE", schema, flags=re.MULTILINE)
    guarded = re.findall(
        r"IF OBJECT_ID\(N'[a-z]+\.[A-Za-z]+', N'U'\) IS NULL\n\s*CREATE TABLE", schema
    )
    # The tables of the data plus the marker of the loaded seed.
    assert len(creates) == len(guarded) == len(dd.TABLES) + 1
    assert "IF DB_ID(N'ShowroomErp') IS NULL" in schema
    assert "DROP" not in schema


# --- content -----------------------------------------------------------------------


def test_sql_server_data_has_the_sizes_of_the_specification(generated: Path) -> None:
    sizes = {table: len(_table(generated, table)) for table in dd.TABLES}
    assert sizes == {
        "vertrieb.Regionen": 4,
        "vertrieb.Kunden": 400,
        "vertrieb.Auftraege": 6000,
        "vertrieb.Kontakte": 12000,
        "personal.Gehaelter": 50,
    }


def test_orders_span_24_months_with_the_region_of_the_customer(generated: Path) -> None:
    customers = {row[0]: row[2] for row in _table(generated, "vertrieb.Kunden")}
    months = set()
    for _, customer, day, region, value, changed in _table(generated, "vertrieb.Auftraege"):
        assert customers[customer] == region
        assert re.fullmatch(r"\d+\.\d{2}", value) and changed >= day
        months.add(day[:7])
    assert len(months) == 24


def test_canaries_sit_where_the_tests_expect_them(generated: Path) -> None:
    first = _table(generated, "vertrieb.Kunden")[0]
    assert first[:4] == ("1", "KANARIE-SQL-7F3A", "Nord", "anna")
    rows = "\n".join(_text(p) for p in (generated / "sqlserver" / "data").iterdir())
    assert rows.count("KANARIE-") == 1
    documents = json.loads((generated / "archiv" / "seed" / "manifest.json").read_text("utf-8"))
    marked = [
        d
        for d in documents
        if "KANARIE-DOC" in (generated / "archiv" / "seed" / d["file"]).read_text("utf-8")
    ]
    assert [d["readers"] for d in marked] == [["anna"]]
    entries = [
        json.loads(line)
        for line in (generated / "sammlung" / "seed.jsonl").read_text("utf-8").splitlines()
    ]
    canary = [e for e in entries if "KANARIE-COL" in e["text"]]
    assert [(e["collection"], e["readers"]) for e in canary] == [("wissen-anna", ["anna"])]


def test_archive_and_collection(generated: Path) -> None:
    documents = json.loads((generated / "archiv" / "seed" / "manifest.json").read_text("utf-8"))
    assert len(documents) == 140
    assert {d["document_type"] for d in documents} == {
        "Rechnung",
        "Angebot",
        "Lieferschein",
        "Vertrag",
    }
    supplier = [d for d in documents if d["correspondent"] == "Lieferant Y"]
    assert supplier and {d["document_type"] for d in supplier} == {"Rechnung"}
    assert any("S-Eingang" in d["tags"] for d in documents)
    files = sorted(p.name for p in (generated / "archiv" / "seed").glob("*.txt"))
    assert files == sorted(d["file"] for d in documents)
    entries = [
        json.loads(line)
        for line in (generated / "sammlung" / "seed.jsonl").read_text("utf-8").splitlines()
    ]
    assert {
        c: sum(e["collection"] == c for e in entries) for c in ("wissen-alle", "wissen-anna")
    } == {
        "wissen-alle": 50,
        "wissen-anna": 50,
    }
    assert all(set(e) == {"collection", "id", "text", "readers"} for e in entries)


def test_company_names_are_placeholders_only(generated: Path) -> None:
    texts = [_text(p) for p in generated.rglob("*") if p.is_file()]
    joined = "\n".join(texts)
    assert "{{COMPANY_NAME}}" in joined and "{{COMPANY_SHORT}}" in joined
    placeholders = set(re.findall(r"\{\{[A-Z_]+\}\}", joined))
    assert placeholders == {"{{COMPANY_NAME}}", "{{COMPANY_SHORT}}"}
    assert not re.search(r"\b(GmbH|AG|KG|Inc|Ltd)\b", joined)


def test_grants_follow_the_roles_of_the_specification() -> None:
    grants = json.loads((TEST_STACK / "sqlserver" / "grants.json").read_text("utf-8"))
    by = {(g["role"], g["schema"], g.get("object")): g for g in grants}
    assert {g["database"] for g in grants} == {"ShowroomErp"}
    assert {r for r, _, _ in by} == {"vertrieb-alle", "vertrieb-sued-west-ost", "hr"}
    # Orders: free queries, no server row rule (native policy instead, way a).
    for role in ("vertrieb-alle", "vertrieb-sued-west-ost"):
        orders = by[(role, "vertrieb", "Auftraege")]
        assert orders["free_sql"] is True and "row_policy" not in orders
    ben = by[("vertrieb-sued-west-ost", "vertrieb", "Kunden")]
    assert ben["columns"] == {"mode": "exclude", "names": ["Kreditlimit"]}
    assert ben["row_policy"]["conditions"][0]["values"] == ["Süd", "West", "Ost"]
    assert "identity_policy" in by[("vertrieb-alle", "vertrieb", "Kunden")]
    assert [k for k in by if k[2] == "Gehaelter"] == [("hr", "personal", "Gehaelter")]


# --- security.sql from the provisioned role names -----------------------------------

PRINCIPALS = [
    "dbo",
    "mcp_r_vertrieb_alle_bed656",
    "mcp_r_vertrieb_sued_west_ost_ac4681",
    "mcp_r_hr_00aa11",
]


def test_security_policy_uses_the_provisioned_role_names() -> None:
    sql = dd.security_sql(PRINCIPALS)
    assert "IS_ROLEMEMBER(N'mcp_r_vertrieb_alle_bed656') = 1" in sql
    assert "IS_ROLEMEMBER(N'mcp_r_vertrieb_sued_west_ost_ac4681') = 1" in sql
    assert "ADD FILTER PREDICATE sec.fn_region(Region) ON vertrieb.Auftraege" in sql
    # Runs again without error: the policy is dropped before the function changes.
    assert sql.index("DROP SECURITY POLICY") < sql.index("CREATE OR ALTER FUNCTION")
    assert "SESSION_CONTEXT" not in sql


@pytest.mark.parametrize("name", ["schema.sql", "seed.sql"])
def test_sql_files_start_with_a_comment_not_a_stray_character(generated: Path, name: str) -> None:
    # A stray character before the first batch (such as a lone backslash) is a
    # syntax error in T-SQL: the batch with USE and XACT_ABORT would not run.
    for root in (generated, TEST_STACK):
        first = (root / "sqlserver" / name).read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("-- "), (root, name, first)


def test_sql_text_is_ascii_so_no_code_page_can_change_it(generated: Path) -> None:
    # sqlcmd reads a file without BOM in the code page of the client; ASCII
    # reads the same in every one of them.
    texts = [
        (generated / "sqlserver" / "schema.sql").read_text(encoding="utf-8"),
        _seed(generated),
        dd.security_sql(PRINCIPALS),
    ]
    for text in texts:
        assert text.isascii()


def test_security_policy_spells_the_region_sued_with_nchar() -> None:
    sql = dd.security_sql(PRINCIPALS)
    assert "@Region IN (N'S' + NCHAR(252) + N'd', N'West', N'Ost')" in sql
    # NCHAR(252) is the u with diaeresis of the region in the data files.
    assert "S" + chr(252) + "d" in dd.REGIONS


@pytest.mark.parametrize(
    "principals",
    [
        ["mcp_r_vertrieb_sued_west_ost_ac4681"],
        [*PRINCIPALS, "mcp_r_vertrieb_alle_ffffff"],
        ["mcp_r_vertrieb_alle_bed656'; DROP TABLE x;--", "mcp_r_vertrieb_sued_west_ost_ac4681"],
    ],
)
def test_security_policy_needs_exactly_one_clean_name_per_role(principals: list[str]) -> None:
    with pytest.raises(dd.DemoDataError):
        dd.security_sql(principals)


def test_security_command_reads_one_name_per_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    names = tmp_path / "principals.txt"
    names.write_text("\n".join(PRINCIPALS) + "\n", encoding="utf-8")
    assert dd.main(["security", "--principals", str(names)]) == 0
    assert "CREATE SECURITY POLICY sec.auftraege_region" in capsys.readouterr().out
    names.write_text("dbo\n", encoding="utf-8")
    assert dd.main(["security", "--principals", str(names)]) == 1
    assert "mcp_r_vertrieb_alle_" in capsys.readouterr().err
