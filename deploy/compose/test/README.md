# Demo data of the test stack

Synthetic data for the joint test stack: every name, number and text is
invented. `make demo-data` writes it with a fixed seed, so expected values in
tests stay fixed; `make demo-data-check` compares it with
[`demo-data.sha256`](demo-data.sha256). Names of the company are the
placeholders `{{COMPANY_NAME}}` and `{{COMPANY_SHORT}}`; the setup of the test
stack replaces them before loading. No file carries a password.

| Path | Content | In git |
|---|---|---|
| [`sqlserver/schema.sql`](sqlserver/schema.sql) | Database `ShowroomErp`; creates only what is missing | yes |
| [`sqlserver/seed.sql`](sqlserver/seed.sql) | Fixed script: bulk-loads the data files in one transaction | yes |
| `sqlserver/data/` | 4 regions, 400 customers, 6 000 orders over 24 months, 12 000 contacts, 50 salaries (UTF-16, tab separated) and the marker `demo.SeedStand.tsv` | generated |
| [`sqlserver/grants.json`](sqlserver/grants.json) | Grants of the SQL tool server for `vertrieb-alle`, `vertrieb-sued-west-ost`, `hr` | yes |
| `sqlserver/security.sql` | Native row policy on `vertrieb.Auftraege` | generated after provisioning |
| `archiv/seed/` | 140 documents (invoice, offer, delivery note, contract) and `manifest.json` with type, correspondent, tags and readers | generated |
| `sammlung/seed.jsonl` | 50 entries each of `wissen-alle` (anna, ben) and `wissen-anna` (anna) | generated |

Canaries: customer `KANARIE-SQL-7F3A` (region north, cared for by anna),
document 8 with `KANARIE-DOC-2C9E` (anna only), entry `wissen-anna-017` with
`KANARIE-COL-5B1D`.

## Loading order

1. `sqlserver/schema.sql`, then `sqlserver/seed.sql` (as the administrator of
   the test instance) with `sqlcmd -v SEED_DIR=<folder of sqlserver/data in
   the container>`. The seed loads all rows in one transaction and a marker
   row `demo.SeedStand` with the digest of the data files. Loading it again
   changes nothing; a database that holds other data stops with error 50001
   and has to be reset.
2. Provision the grants of `sqlserver/grants.json` with the tool server.
3. List the role names the tool server created and write the row policy:

   ```sh
   uv run python scripts/demo_data.py security --principals names.txt > deploy/compose/test/sqlserver/security.sql
   ```

   `names.txt` holds one name of `sys.database_principals` per line. The
   command needs exactly one role `mcp_r_vertrieb_alle_<hex>` and one
   `mcp_r_vertrieb_sued_west_ost_<hex>` and stops otherwise. The file drops
   and recreates the policy, so it runs again without error.
   All SQL files are ASCII (the region `Süd` is written with `NCHAR(252)`), so
   `sqlcmd` reads them the same in every code page; the rows with umlauts come
   from the UTF-16 data files.
4. Archive and collection: load `archiv/seed/` with the readers of
   `manifest.json` and `sammlung/seed.jsonl` with the embedding model of the
   test stack.
5. Datasets and metrics in Data, over the API with the token of a person with
   `data-author` (read from the environment, never from the command line):

   ```sh
   DATA_SEED_TOKEN=... uv run python -m papaia_data.demo --url https://<data> --content-hash sha256:<hash of the catalog entry>
   ```

   It creates the dataset `auftraege` and the metrics `auftragswert` and
   `auftragsanzahl`. A second run writes nothing; an object changed in
   between gets a new version with the defined content.
