# papaia Data add-on

The package the platform core installs to run Data. Data needs the core
(proxy, identity service) and nothing else: Flow and Studio are not required.
The core must be 1.13.0 or later (contract generation 22): it issues the
audit client certificate of `papaia-data`, writes the allow list of the
audience `papaia-data` before every start of the add-on and joins `data` to
Studio's module network while Studio is there (section "Networks"). An older
core refuses the add-on.

| File | Content |
|---|---|
| `papaia-app.yaml` | Manifest: contract generation 22, `exposes:` (the interface `data.console` and the four roles), ingress, networks, install prompts, `client_keys`, the backup declaration of every volume (`volumes:`) and the restore action `erasure-replay` (`actions:`) |
| `docker-compose.yml` | The two services `data` and `data-db`, the one-shot copy of the erasure key and the model key `data-erasure-key`, and the one-shot copy of the audit certificate `data-audit-init` |
| `integration/data-audit/copy-client.sh` | The copy step of `data-audit-init` (section "Audit") |
| `.env.example` | Every variable of the compose file; the core seeds the add-on's `.env` from it |

## What runs

| Service | Image | Networks | Volumes |
|---|---|---|---|
| `data` | `ghcr.io/fidonis/papaia-data`, version and digest (`deploy/images/data/Containerfile`), port 8080 | `data-net`, `data-db`; Studio's module network while Studio is there | `data-keys` (private keys of `papaia-data-ui` and `papaia-data`, in every backup); root file system read-only, `/tmp` as tmpfs, CA directory of the core read-only under `/certs`, `$PAPAIA_CONFIG_DIR/addons/papaia-data/keys` for the public key sets, `$PAPAIA_CONFIG_DIR/platform/services.json` read-only |
| `data-db` | PostgreSQL 16.16, version and digest | `data-db` (internal) | `data-db` (in every backup); root file system read-only, `/tmp` and `/var/run/postgresql` as tmpfs |
| `data-erasure-key` | the image of `data`, one-shot | none | copies `$PAPAIA_CONFIG_DIR/security/erasure-hmac` into `data-erasure-key` and `PAPAIA_MODEL_KEY` of `$PAPAIA_CONFIG_DIR/addons/papaia-data/.env` (read-only) into `data-model-key`, and hands both copies and the volumes `data-keys` and `papaia-erasure` to the account of the configuration directory, then exits; starts as root with `CHOWN` and `DAC_READ_SEARCH` only |
| `data-audit-init` | the image of `data`, one-shot | none | copies the audit client certificate of `$PAPAIA_CONFIG_DIR/infra/audit/clients/papaia-data` (read-only) into `data-audit-client` for the account of the configuration directory, all three files or none, then exits, also without a certificate; starts as root with `CHOWN` and `DAC_OVERRIDE` only |

`data` also mounts the volume `papaia-erasure` (local copy of its erasure
journal), `data-erasure-key` read-only and `data-model-key` read-only at
`/run/secrets` (its key for the model gateway as the file
`/run/secrets/data-model.key`; never an environment variable, and no Compose
secret, which Compose 5.6 refuses for a read-only service;
`docs/adr/0027-modellschluessel-als-datei-aus-dem-einmaldienst.md`), and
`data-audit-client` read-only at `/run/papaia-data/audit` (the copy of its
audit client certificate, section "Audit"). None of the four is ever backed
up: the journal is kept at the backup target, the installation key in the
core's configuration directory, the core makes the model key again, and the
audit certificate is copied anew at every start. The compose file mounts
nothing of the backup target: with its profile `lifecycle` the core creates
`erasure-journal/papaia-data.jsonl` there and binds that one file into
`data` at `/var/lib/papaia-backup/erasure-journal/` (contract generation 14;
`docs/adr/0026-loeschjournal-bindet-der-kern.md`).

Both images are named by version and digest, in `docker-compose.yml` and in
`.env.example`; a mirror keeps both and changes the name only. `data` runs
without capabilities as the account of the configuration directory (`UID`
and `GID` of the core's `.env`), which owns the erasure journal the core
binds in; `data-db` starts as root with five
capabilities to hand its directories to the postgres user and runs the server
as that user (reasons and verification: `docs/images.md`).

No service publishes a host port. The core's proxy reaches `data:8080` on
`data-net`; the identity service, the model gateway and the audit store
`papaia-audit` join the same network. `data-db` is on the
internal network `data-db` only, which no core service joins and which has no
way out.

Studio's networks are internal and its gateway does not join `data-net`.
`networks.join_addons` of the manifest therefore makes `data` a member of
`${PAPAIA_PROJECT:-papaia}-papaia-studio-modules`, the internal network Studio
offers other modules, while Studio is installed and running: Studio's gateway
reaches `data:8080` there, and Data reaches Studio's gateway there once
Studio's catalog entry declares the handover. The entry is optional: without
Studio, Data installs and starts without a warning. Which caller Data admits
stays a matter of the token and the core's allow list, not of the network.

The client `papaia-data` (audience and chain holder), the sign-in client
`papaia-data-ui`, the roles `data-member`, `data-author`, `data-reviewer`,
`data-admin` and the exchange scope `aud-papaia-data` come from the core's
realm template. Data never calls the admin interface of the identity service.

## Sign-in

Data's own interface signs persons in through `papaia-data-ui` only (code flow
with PKCE S256, client authentication `private_key_jwt`). `papaia-data` signs
nobody in; it is the audience of Data's API and only exchanges tokens it
received from Studio.

- Key: at its first start `data` creates an EC P-256 key pair. The private
  key stays in the volume `data-keys` (`/var/lib/papaia-data/keys`, readable
  by the service user only). The public key set is written to
  `$PAPAIA_CONFIG_DIR/addons/papaia-data/keys/papaia-data-ui.jwks.json`; the
  manifest declares it under `client_keys`, and `papaia-ctl realm sync` (or
  `papaia-ctl realm keys apply papaia-data`) registers it at the client. A
  key file readable by group or others, a symbolic link or any key but EC
  P-256 stops the start (exit 2); the message names the file, never its
  content.
- Addresses: the manifest declares under `client_addresses` the redirect path
  `/auth/callback` and the path `/` after the sign-out on the host of
  `DATA_PUBLIC_URL`; `papaia-ctl realm sync` registers exactly these at
  `papaia-data-ui`. Nothing is entered by hand in the identity service.
- Session: kept in the working memory of `data` only. The browser holds a
  random key in the cookie `__Host-data-session` (`HttpOnly`, `Secure`,
  `SameSite=Lax`, path `/`), never a token. The session ends with its access
  token (at most 300 s); the next sign-in runs without a password over the
  single sign-on session. A sign-out in any module therefore reaches Data
  within that time. A restart of `data` ends every session the same way.
- Exchange: for a source or the handover to Studio, the session's own token
  is exchanged in one hop for exactly one audience (`mcp-mssql`,
  `mcp-paperless`, `mcp-qdrant`, `papaia-studio`); an exchanged token is used
  for at most 60 s. A token Data received or got from an exchange is never
  exchanged by `papaia-data-ui`; the identity service refuses it as well
  (policy `data-self`).

## Handover to Studio

Studio's handover endpoint comes from the platform catalog as well: the entry
with the audience `papaia-studio` that admits persons and declares
`POST /api/v1/handover`. Without that entry, or with Studio stopped, Data does
not offer the handover and says so. The session token of Data's interface is
exchanged in one hop for `papaia-studio` (policy `data-handover`); no other
token is ever exchanged for Studio. The handover schema is part of the image;
there is no setting for it. Handovers are kept in `data-db` (table
`data.handovers`, migration 0003) and are part of every backup of the volume.

Studio's gateway reads metric versions with the viewer's token for
`papaia-data` and reports the usages in its apps with the owner's token. The
`azp` allow list of the core must therefore release `papaia-studio-gateway`
for the audience `papaia-data` with the effects `read`, `write` and `delete`.
Usages are kept in `data-db` (table `data.usages`, migration 0004).

## Sources and the chain exchange

Data reaches sources only through the platform catalog
(`$PAPAIA_CONFIG_DIR/platform/services.json`, mounted read-only at
`/run/papaia/platform/services.json`). A catalog entry of kind `mcp` that
admits persons and declares a reading tool is a source; a newly installed
entry appears within 60 s without any change to Data, a removed one answers
"source not available" (`upstream_unavailable`). Data holds no address, no
credential and no token of a source; it names catalog ids only.

Every source call runs with the token of the acting person, exchanged for
exactly the entry's audience:

- A call from Studio arrives with a token for `papaia-data`. The chain holder
  `papaia-data` exchanges this received token (policy `data-chain`: its `azp`
  must be an upstream origin, first delivery `papaia-studio-gateway`, its
  `aud` exactly `papaia-data`) for `mcp-mssql`, `mcp-paperless` or
  `mcp-qdrant`, never for anything else. At the source, `sub` is the person,
  `azp` is `papaia-data` and the origin comes from the policy. A header
  `X-Papaia-Origin-Azp` is information only: Data sends the `azp` of the
  received token, and a different header in a request to Data is recorded
  as `origin_header_mismatch` without changing the decision.
- A call of Data's own interface is exchanged by `papaia-data-ui` in one hop
  (see above).
- A token without a person (service account) reaches no source.

The chain holder authenticates with a key of its own, created like the one
of `papaia-data-ui` (`/var/lib/papaia-data/keys/papaia-data.pem`, public set
`$PAPAIA_CONFIG_DIR/addons/papaia-data/keys/papaia-data.jwks.json`, declared
under `client_keys`). Exchanged tokens are kept in working memory for at most
60 s, per person and audience, never across persons. The arguments of a call
are checked against the input schema the catalog declares, compiled on its
own with an empty registry: a reference that does not point into the schema
is refused as a changed source and never fetched. Only tools with the effect
`read` are called, and only entries and tools whose names `papaia.audit/1`
can record. Each call writes one `papaia.audit/1` row of the calling side
(`role: caller`; person, the exchanging client as `azp`, target audience, the
origin as the source records it, entry, tool as `operation`, result and kit
error code; no token, no argument, no content). A source that refuses the
person answers "no access" (403, `forbidden_or_not_found`), never a server
error. One call to a source, all of its requests together, ends after the
time limit of the source, at most 30 s (`upstream_unavailable`, reason
`source_timeout`); see "Protection of the sources" below.

A source that refuses a call answers with the shared error envelope; Data
takes its error class and shows the person only the fixed texts of the
platform for that class (for example "Der Inhalt ist nicht vorhanden oder
nicht für Sie freigegeben."), never the text of the source. The source's own
code is written to the log as the reason (`source_<code>`), next to the
correlation id.

### SQL Server (way a)

A dataset whose source is the tool `sql_run_select` of the SQL tool server
(`mssql-mcp-rbac`) is read in two calls, both as the person: first
`sql_describe_object` for the columns the person may read and their types,
then exactly one reading statement. The dataset names its object as
`<database>.<schema>.<object>`, where `<database>` is the database name the
tool server lists (`sql_list_databases`); objects in `sys` and
`INFORMATION_SCHEMA` are refused. The statement is built from the dataset and
metric versions only: the columns as the server spells them, one aggregate of
the fixed list, filters as literals of the column's own type (`N'..'` for
`nvarchar`/`nchar`, `'..'` for `varchar`/`char`, ISO dates, plain numbers,
`0`/`1` for `bit`), `TOP` 10 001. When a column the metric needs is not
readable for the person, Data answers "no access" before any statement is
sent, so there is never a partial number; an object the person may not read
reads exactly like one that does not exist. More than 10 000 groups give no
number either.

Prerequisites at the tool server (its documentation):

- `MSSQL_FREE_SQL_ENABLED=true`, the database with free SQL, and grants with
  `free_sql=true` for the roles that read through Data;
- `MSSQL_FREE_SQL_CLIENTS` contains `papaia-data` and `papaia-data-ui` (the
  default);
- a release of `mssql-mcp-rbac` with the strict predicate form on objects
  with native row-level security, 0.1.0 or later. Data reads provider and
  version from the catalog entry and does not use way a with any other SQL
  server (`contract_mismatch`, reason `sql_strict_mode_missing`). Way b
  (`sql_query_table`) is not offered yet.

### Reference sources: archive and collections

Data reads two reference sources, each only through the tools its catalog
entry declares and each with the token of the acting person:

- **Archive** (`paperless-mcp-rbac`, audience `mcp-paperless`): documents are
  counted in Data over every page of `search_documents` (100 per page,
  ordered by id), named per document type through `list_document_types`. A
  document whose type the person may not see counts without the type's name.
  A selection of more than 10 000 documents, or more document types than one
  answer holds, gives no number (`result_incomplete`); an archive that changes
  between two pages gives none either (`source_changed_while_reading`).
- **Collections** (`qdrant-mcp-rbac`, audience `mcp-qdrant`): entries are
  counted per collection with `list_collections` (only the collections the
  person may read) and `get_collection_info`. A collection the person may not
  read is never asked for; a selection that leaves none answers "no access"
  (403, `forbidden_or_not_found`), whether the collection exists or not.
  The count is the size of the whole collection. Admit only collections
  without rules per entry as a dataset: for a collection with such rules the
  size would include entries the person cannot read.

Every count carries its provenance: catalog id, version and content hash of
the entry, the tools called with their arguments (so the call can be repeated
as a direct query at the tool server with the person's own token), the rows
read, whether the reading was complete, the person and the correlation id that
the audit rows of Data and of the source share. Each call writes its own audit
row. When what the entry offers changes between two calls of one reading (its
approval hash, the entry without `state` and `azp`), the reading gives no number
(`source_changed_while_reading`); a stop and start of the add-on or a newly
approved caller is no such change.

### Evidence of every number, no stored results

Before a number leaves Data, the evidence of its reading is written to
`data-db` (table `data.evidence`); the total and every group of the count name
its `evidence_id`. A reading beyond the row limit gives no number
(`result_incomplete`), but its evidence is written with `complete: false`.

- The evidence holds how a number was computed, never what it gave: no
  result, no sample row, no value of the source. Values of a selection and
  value arguments of the calls (search text, collection names, filter values)
  are kept as their SHA-256 only. Logs carry ids, counts and durations only.
- There is no result cache, not even per person: every reading calls the
  source again with the token of the person who asks, also for identical
  parameters right after someone else. The only cache on the way is the
  exchanged token, kept per person and audience for at most 60 s.
- An evidence is shown to the person who read it; for anyone else it does not
  exist (403 `PK-ACCESS-001`, as for an unknown id).
- The sample (at most 20 rows) is read when the person opens it, with that
  person's token, and is never stored. The selection is sent again in the
  body, so its values reach no address or access log; it must give the same
  protected form as the evidence (else 422 `PK-INPUT-001`).
- Data adds no volume for results: `data-db` is the only volume with
  content; `data-keys` holds the private keys of the two clients only.

### Proof report: the one write

Data writes to one source only: `upload_document` of the archive's tool
server, for the proof report of an analysis, after the person confirmed
target and title in the dialog. The call uses the person's exchanged token
(`mcp-paperless`), is made at most once and is never repeated after a time
out. The target must declare `upload_document` with effect `write`, retry
`at_most_once` and a `data_class_max` at least the analysis' class; otherwise
Data does not offer it. Paperless makes the uploading person the owner; set
up the archive without default shares (no default owner permissions for other
users or groups), so that nobody else finds the report. Data's audit row
(`archive_analysis`) and the row of the upload call (`upload_document`, effect
`write`) share the correlation id with the tool server's own row.

| Route | Purpose |
|---|---|
| `GET /auth/login?next=<path>` | Start the sign-in; returns to the local path afterwards |
| `GET /auth/callback` | Answer of the identity service (`DATA_PUBLIC_URL/auth/callback`) |
| `POST /auth/logout` | End the session and the single sign-on session |
| `GET /api/v1/session` | 200 with the remaining lifetime; 401 without sign-in, 403 without a Data role |
| `GET /api/v1/sources` | The sources of the platform catalog with their reading tools (catalog ids, no addresses); 401 without sign-in, 403 without a Data role |
| `GET /api/v1/sources/{id}/protection` | Limits and lock of a source; `data-admin` only |
| `PUT /api/v1/sources/{id}/limits` | New limits `max_rows`, `timeout_s`, `concurrent`; `data-admin` only |
| `POST /api/v1/sources/{id}/lock` | Lock a source, body `{"reason": "<text>"}`; `data-admin` only |
| `POST /api/v1/sources/{id}/unlock` | Lift the lock, body `{}`; `data-admin` only |
| `GET /api/v1/evidence/{id}` | The caller's own evidence of a number (`papaia-data.evidence/1`); 403 for anyone else's or an unknown id, 422 for a malformed id |
| `POST /api/v1/evidence/{id}/sample` | `{"selection": {...}}` as in the reading; at most 20 rows read now with the caller's token (`papaia-data.evidence-sample/1`), never stored |
| `GET /api/v1/analyses/{id}/export?version=n` | Whether the CSV export of the caller's analysis version is offered (`offered`), with its class and the export limit |
| `GET /api/v1/analyses/{id}/export/csv?version=n` | ZIP with `daten.csv` and `nachweis.txt`, read now with the caller's token, never stored; 403 `DATA-CLASS-EXPORT` above the export limit |
| `GET /api/v1/definitions/export` | Dataset and metric versions without values (`papaia.data-definitions/1`) |

The pages of the interface (`/`, `/catalog`, `/reviews`, `/admin/...`,
`/help`) send a browser without a session to the sign-in and answer 403 for a
role that may not open them. The frame reads the platform catalog from the
folder `platform/` of the core's configuration, mounted read-only
(`DATA_CATALOG_FILE`); without the file the frame shows Data without the module
switcher.

### Data classes and export

Every dataset version carries a class of the platform scale. It is at least
the `data_class_max` that the source's reading tool declares in the platform
catalog; a lower class is refused (422 `DATA-CLASS-TOO-LOW`). A dataset
without a class takes the declared class, and a tool that declares none (or a
source the catalog does not list) counts as the highest class,
`professional_secret`. Metric versions are at least the class of their
dataset, analyses carry the highest class of their metrics.

The CSV export of an analysis is offered up to `DATA_EXPORT_CLASS_MAX`
(default `internal`, set in `.env`); above it the interface does not offer
the export and the API answers 403 `DATA-CLASS-EXPORT` before anything is
read. Raise the limit only for classes whose results may leave the platform as
files. Each export leaves one audit row (`export_analysis`) with the class and
the size, never a value.

## Protection of the sources

Data keeps its own calls within limits, so a source system is never
overloaded from Data. The limits are limits of the one `data` process.

| Limit | Default and highest value | Where it is set |
|---|---|---|
| Rows in a result | 10 000 | per source, at run time (`max_rows`) |
| Time per call | 30 s | per source, at run time (`timeout_s`) |
| Calls at the same time | 4 | per source, at run time (`concurrent`) |
| Calls at the same time per person | 2 | `DATA_LIMIT_PERSON_CONCURRENT` in `.env` (1 to 4) |
| Calls per person in any minute | 60 | `DATA_LIMIT_PERSON_PER_MINUTE` in `.env` (1 to 600) |

- A call beyond a limit does not reach the source: 429 `rate_limited`
  (`PK-RATE-001`) with a retry hint in seconds (`source_busy`, `person_busy`
  or `person_rate` in the log). Other persons and other sources are not
  affected. A refused call does not count for the minute.
- A call that takes longer than the time limit is ended and the connection
  to the source is closed (`upstream_unavailable`, `source_timeout`).
- A result with more rows than the row limit shows no number
  (`invalid_input`, `result_incomplete`): narrow the selection.
- A person with `data-admin` (Data-Verwalter) can tighten the limits of a
  source and lock it, through the routes above. A change applies to the next
  call without a restart and is kept in `data-db` (table
  `data.source_protection`), so it survives a restart. Limits above the
  values in the table are refused (422).
- Locking a source refuses every new call at once, whichever way it comes in
  (Data's interface, the API, a chain from Studio), with
  `upstream_unavailable` (`source_locked`), and ends its running calls at
  once, well within 10 s; other sources keep working. Unlocking restores the
  source without a restart. This is Data's own first stage; the lock at the
  source's tool server stays the decisive one for every module.
- Every change of the limits or the lock, also a refused one, writes one
  `papaia.audit/1` row (`set_source_limits`, `lock_source`, `unlock_source`,
  object `{type: source, id: <catalog id>}`). The reason of a lock is shown
  in the protection route only, never written to the audit.
- Every source call row of the calling side carries the duration
  (`detail.duration_ms`) and the number of rows (`detail.rows`), never a value.

## Roles and rights check

The manifest declares four realm roles; the core's realm sync creates them,
and `data-admin` joins the composite `papaia-admin`. A person gets a role in
the user page of the Manager.

| Role | Shown as |
|---|---|
| `data-member` | Data-Anwender |
| `data-author` | Data-Autor |
| `data-reviewer` | Data-Prüfer |
| `data-admin` | Data-Verwalter |

`data` checks every API request on the server, never in the interface. Each
API route has one rule (operation, effect, admitted roles); the full matrix is
[`apps/data/role-matrix.json`](../../apps/data/role-matrix.json). The service
refuses to start with a route that has no rule. Only health and the sign-in
routes go without the check.

- With `Authorization: Bearer`, the token alone decides: the shared check
  chain of the platform with the audience `papaia-data` (signature, issuer,
  access token, exactly one audience, `azp` in the allow list, a person and no
  service account, one of the route's roles in the claim `roles`, the effect
  released for the `azp`). The claim `scope` is never read.
- Otherwise the session of the interface decides, with the realm roles of the
  token it was signed in with. A removed role applies at the next sign-in, at
  the latest after 300 s.
- No token and no session: 401. A missing role: 403; a browser gets the page
  "Kein Zugang" without any list of objects.
- Every refusal writes one `papaia.audit/1` row (`result: denied`, with the
  correlation id, never a token) to the audit outbox (see "Audit" below). A
  request without a session or a valid token names no person: its row is the
  sign-in event `login_failed`, with the operation and the error code. Opening
  a page before signing in leaves such a row, too.
- Allow list: the core's realm sync writes
  `$PAPAIA_CONFIG_DIR/security/addon-azp/papaia-data/azp-allowlist.json`
  from the confirmed pairings of the audience `papaia-data` and replaces it
  on every change; `data` mounts that folder read-only and reads the file
  again whenever it is replaced, without a restart. While it is missing, a
  folder, unreadable, invalid or releasing the chain holder, no client is
  released and every bearer token is refused; the log names the reason once
  per change, `data` keeps running.
- Four eyes (E-18): `data` mounts the core's folder
  `$PAPAIA_CONFIG_DIR/platform` read-only and reads `approvals.four_eyes`
  from `services.json` there, at most every 30 s; there is no setting of Data
  itself. Change it with `tools/papaia-ctl settings set approvals.four_eyes
  on|off` in the core (profile `kritis`: always `on`). Without a valid
  catalog four eyes count as on: nobody can review their own metric version.

## Install

1. Set the public address of the interface in the root `.env` of the core,
   for example `DATA_HOST=https://data.example.com`. The core names the proxy
   host after the host key `data` and refuses to list Data in the catalog
   without this address. The install takes it as `DATA_PUBLIC_URL`.
   Create the folder for the public key set as the account that owns the
   configuration directory, which `data` runs as, writable by it only (the
   realm sync refuses a folder writable by others):

   ```sh
   install -d -m 0755 "$PAPAIA_CONFIG_DIR/addons/papaia-data/keys"
   ```

   The compose file mounts the folder
   `$PAPAIA_CONFIG_DIR/security/addon-azp/papaia-data`; the core creates it
   with an empty list before `up`, and its realm sync fills the list. It also
   mounts the folder `$PAPAIA_CONFIG_DIR/platform`, which the
   core's catalog render creates, and the installation key
   `$PAPAIA_CONFIG_DIR/security/erasure-hmac` (the core creates it with its
   `lifecycle` profile). Compose creates none of them: without the key the
   project does not start. The folder of the audit client certificate,
   `$PAPAIA_CONFIG_DIR/infra/audit/clients/papaia-data`, is the one Compose
   creates when it is missing, so Data starts without the certificate and
   keeps its audit rows until the core issues it (section "Audit"). The erasure journal at the backup target is the
   core's to bind (`backup target init`, profile `lifecycle`); without it
   deletions go to the local copy with a provisional sequence number and the
   health of `data` reports the target as unreachable.
2. Install and start:

   ```sh
   tools/papaia-ctl addon install papaia-data --path=<checkout>/deploy/papaia-addon
   tools/papaia-ctl start
   tools/papaia-ctl addon start papaia-data
   ```

   The install generates `DATA_DB_PASSWORD` and `DATA_DB_SERVICE_PASSWORD`
   and takes the issuer (`OIDC_ISSUER`) and the configuration directory from
   the core. A core that
   checks images against its signed bill of materials refuses an image outside
   it; see the core's documentation on `--accept-unlisted-images`.
   `DATA_IDENTITY_INTERNAL_URL` defaults to the bundled identity service on
   the add-on network (`https://keycloak:8443/realms/papaia`). With an
   external identity provider (`AUTH_PROVIDER=external_oidc`), set it empty in
   the add-on's `.env`; Data then asks the issuer address itself.
3. `tools/papaia-ctl status` shows Data with its state; the manager lists it
   under its modules from the platform catalog.

Remove with `tools/papaia-ctl addon stop papaia-data` and
`tools/papaia-ctl addon uninstall papaia-data`; the catalog entry and the realm
objects of Data go with it. The volumes `data-db`, `data-keys` and
`papaia-erasure` are kept, and so is the journal at the backup target;
`uninstall --clean-up` removes the volumes as well. Deactivating and
activating Data again (`addon stop`, `addon start`, or `uninstall` without
`--clean-up` and `install` again) therefore keeps every definition, version,
review status and audit row (DAT-32-A5).

## Upgrade

A new image migrates `data-db` at its start, before it serves anything
(`apps/data/src/papaia_data/db/migrate.py`): every missing migration in one
transaction under a lock against a second start, recorded with its SHA-256,
so a second start changes nothing. A migration that fails leaves the
database as it was and the service does not start; the log names the
migration. A database newer than the image, or a changed migration, stops
the start too. There is no way back but a restore point taken before the
upgrade (`tools/papaia-ctl rollback -y`, which runs `erasure-replay` as
below). A first install on a core that runs without Data is an `addon
install` as above, after the core's own upgrade.

## Backup and restore

`tools/papaia-ctl backup` archives the volumes the manifest declares with
`backup: include`: `data-db` (definitions with their versions and review
status, usages, projects, the audit outbox) and `data-keys` (the private keys
the realm knows; the backup is encrypted). It never archives
`papaia-erasure`, `data-erasure-key`, `data-model-key` and
`data-audit-client`. Data stores no result rows of a
source, so no backup holds one (DAT-07, DAT-33-A3).

Every deletion in the personal area first writes one line to the erasure
journal `$PAPAIA_BACKUP_DIR/erasure-journal/papaia-data.jsonl` (with the
local copy in `papaia-erasure`): `project:<id>`, the HMAC of the person
under `erasure-hmac`, kind, time and reason, never a question or a title.
The database keeps the last line it applied (`data.erasure_applied`).

- **Restore.** `tools/papaia-ctl restore` (and `rollback`) brings `data-db`
  back and, with the database up and before `data` starts, runs the module
  action `erasure-replay` (`python -m papaia_data erasure-replay` in the
  service `data`, contract generation 14): it migrates the restored database
  and deletes every project the journal names after its last applied line
  again. Exit 1 (journal at the target not reachable, damaged or with a gap,
  or a line Data did not write) keeps Data down; the core runs it again at
  the next start. Each run writes one `erasure_replayed` audit row with the
  count, never a reference.
- **Without a journal at the backup target** (the `lifecycle` profile is off,
  the default of the core). The core runs the same action with
  `PAPAIA_ERASURE_TARGET=none`; the label `de.fidonis.erasure.local-copy: "1"`
  on `data` tells it that Data knows the case (core 1.14.0). Data applies every
  line of the local copy in `papaia-erasure` and prints the `erasure_replayed`
  row on standard output with `detail.source: local_copy` and
  `detail.local_copy`: `complete`; `behind`, the copy ends before the restored
  database, so deletions may be missing; or `missing`, there is no line at all.
  All three end with 0 and Data starts; the core warns the operator about the
  last two, whose deletions have to be repeated by hand. A damaged copy still
  ends with 1. The volume is never backed up, and `restore --restart-clean`
  and `rollback` delete it, so the copy is `missing` afterwards.
- **Restored without `restore`** (a VM or volume copy brought back by hand).
  At every start `data` compares `data.erasure_applied` with the journal at
  the target, the mirror and its local copy (kit start check). Behind the
  journal, or with a value it cannot read, it is not ready: `/healthz` says
  `down`, every request except the probes gets 503 `PK-UPSTREAM-001` with
  `Retry-After: 60`, and the log carries the sentence "Datenstand älter als
  das Löschjournal (z. B. nach Rückspielen einer VM-Sicherung). Ausführen:
  papaia-ctl recover-snapshot". Data never applies the journal on its own:
  `papaia-ctl recover-snapshot` or the core start gate does. With the target
  unreachable and the local copy level, `data` runs provisionally
  (`degraded`) and checks again every 15 minutes.
- **Core start gate.** The gate calls `POST /internal/lifecycle` with
  `{"action": "erasure-replay"}` or `{"action": "post-restore"}` on a
  listener of its own, port 8443, with mutual TLS. It runs when
  `DATA_LIFECYCLE_CERT_FILE`, `DATA_LIFECYCLE_KEY_FILE` and
  `DATA_LIFECYCLE_CA_FILE` (Data's certificate and key of the platform PKI
  and the CA of its callers) are set; the caller is the common name of the
  verified client certificate and must be one of `DATA_LIFECYCLE_CALLERS`
  (default `papaia-lifecycle`). Port 8080 does not know the route. Data
  holds no delegations, so `post-restore` answers with no counts. The
  compose file does not wire this listener yet: the core's lifecycle network
  and the certificate come with the core start gate.

## Health

`GET /healthz` answers without sign-in with `{"status": ...}` and nothing else
(kit schema `healthz.v1`):

| Database | Identity service | `/healthz` | `/readyz` |
|---|---|---|---|
| reachable | reachable | 200 `ok` | 200 `ok` |
| reachable | unreachable | 200 `degraded` | 503 `degraded` |
| unreachable | any | 503 `down` | 503 `down` |

With the erasure journal, the start check counts as well: behind the journal
or unknown gives 503 `down` on both; checked against mirror or local copy
only gives `degraded` on `/healthz` and 200 on `/readyz`.

The container health check runs `python -m papaia_data.probe`; it passes on
`ok` and `degraded`. Probe results are kept for five seconds; concurrent
requests share one refresh.

"Identity service reachable" means: the discovery document fetched from
`DATA_IDENTITY_INTERNAL_URL` (or, when empty, from `DATA_IDENTITY_URL`) names
exactly `DATA_IDENTITY_URL` as its `issuer`. The issuer is the browser-facing
address and is compared as configured, trailing slash included.

## Audit

Every query of a source, every write (definitions, review status, interface
settings) and every refusal leaves exactly one `papaia.audit/1` row (DAT-25,
PLT-19). Rows hold identifiers only: person, client, catalog entry,
operation, object as `<id>@<version>`, result, error code and correlation
id; never a search text, a title, a value, a result or a token.

- The rows go through the platform kit's audit writer into the outbox of
  `data-db` (tables `data.audit_outbox` and `data.audit_outbox_state`,
  migration 0007). The row of a write is written in the write's own
  transaction: neither exists without the other. A query's or a refusal's
  row is committed before the answer leaves; when it cannot be written, the
  request fails instead of going ahead unrecorded.
- `data-db` has two roles. The owner of the schema (`DATA_DB_USER`, the
  superuser the database image creates, password `DATA_DB_PASSWORD`) applies
  the migrations at start and closes its connection. The service then works
  as `data_service` (password `DATA_DB_SERVICE_PASSWORD`): no superuser, no
  owner of a table, member of no role. Every start sets its attributes and
  password again; a membership in another role stops the start.
- With the service's role the database refuses to change or delete an audit
  row, to empty the outbox, to set its counter back and to switch the
  triggers off (`session_replication_role`, `DISABLE TRIGGER` and
  `DROP TRIGGER` need superuser or owner rights) (DAT-25-A3). A row leaves
  only after `papaia-audit` acknowledged it, through the function
  `data.release_audit_row`, and only while it is the front row in
  `source_seq` order. The triggers also hold for the owner: no change, no
  emptying, one row per statement, front row only. The owner is the
  operator's role and can switch them off; such an intervention is found by
  the hash chain of `papaia-audit`, and a front row removed before delivery
  leaves a gap in `source_seq` that `papaia-audit` refuses and reports.
- Delivery to `papaia-audit` (`POST /v1/ingest`, mutual TLS only) uses the
  audit client certificate the core issues for the source `papaia-data` from
  the ingest CA of `papaia-audit`, which takes no certificate of the platform
  PKI. The core writes `client.crt`, `client.key` (mode 0600) and `ca.crt`
  (that CA) to `$PAPAIA_CONFIG_DIR/infra/audit/clients/papaia-data`, owned by
  root or by the account of the configuration directory, whichever ran
  `papaia-ctl`. Before every start the one-shot `data-audit-init` copies the
  three files into the volume `data-audit-client` for the account `data` runs
  as: all three or none, never through a link, staged and renamed into place,
  the folder 0700 and the key 0600. It mounts that one folder read-only (never
  the folders of the other sources), runs as root with `CHOWN` and
  `DAC_OVERRIDE` only and without network, and always exits 0.
- `data` reads the copy from `DATA_AUDIT_CLIENT_DIR`
  (`/run/papaia-data/audit/client`) and sends to `DATA_AUDIT_URL` (default
  `https://papaia-audit:8443/v1/ingest`, https only; the core attaches
  `papaia-audit` to `data-net`). It checks the server against `ca.crt` of the
  folder and reads the files again whenever one of them changes. Missing or
  unusable files never stop the start: the rows wait, complete, in the
  outbox, the log of `data` names the missing files at its start, and the
  kit's log names `audit_client_missing` or `audit_client_unusable` at every
  attempt. The outbox is part of `data-db` and of its backup. A certificate
  the core issues or replaces (`papaia-ctl audit cert papaia-data`) is taken
  at the next `papaia-ctl addon start papaia-data`. Every row names the writer
  `papaia-data`, the source of the certificate; `papaia-audit` refuses a row
  of another writer.
- Data serves no route that reads the audit. The audit is read where it is
  kept, in `papaia-audit`; the administration menu of Data links to the
  manager's audit page.
