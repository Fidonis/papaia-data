# papaia Data

Analytics module of the Fidonis AI Plattform. The first release is a guided
key figure layer over the sources the platform already connects: a dataset, a
key figure and an analysis are named definitions with immutable versions, a
review status and a responsible person. Every number is computed when it is
requested, in the source, with the identity of the person who asks, and carries
its provenance (query, source, time, version). A confirmed analysis is handed
over to Studio as a versioned reference without data; Studio builds the
dashboard and fetches the numbers through papaia Data with the identity of the
viewer. papaia Data keeps no copy of source data, no result cache and no source
credentials, and a language model only suggests which existing key figure
fits a question. Nobody sees more through papaia Data than they may see at the
source.

> **Status:** first release (0.1.0) in development; nothing is released or
> supported yet. Its scope is set in [ADR 0019](docs/adr/0019-zuschnitt-des-ersten-release.md);
> the status file is [docs/spec/STATUS.md](docs/spec/STATUS.md). Prediction,
> model building with a sandbox and dashboards inside papaia Data are deferred.
> Release candidates are not acceptance: penetration test, pilots and legal
> review are open.

## Repository layout

| Path | Content |
|---|---|
| `apps/` | Service and user interface of the first release (in development) |
| `apps/data/` | Service `data` (Python package `papaia_data`): health, sign-in, the rights check, the definitions (datasets, metrics, analyses), the module API for the personal area (see below) and the interface; role matrix in `apps/data/role-matrix.json`, migrations of `data-db` in `apps/data/src/papaia_data/db/migrations/` |
| `apps/data/src/papaia_data/ui/` | Interface in the frame of the platform kit: pages, texts (`i18n/export/{de,en}.json`) and their glossary map |
| `ui/` | Interface lists read by the kit's checks: page list (`pages.yaml`), known accessibility findings (`a11y-known.yaml`), known design findings (`design-known.yaml`) |
| `deploy/papaia-addon/` | Add-on package the core installs: manifest, compose file, `.env.example` |
| `deploy/compose/dev/` | Local PostgreSQL and Keycloak with synthetic users |
| `deploy/images/` | Image of the service `data` and the image rules (`images.toml`; see `docs/images.md`) |
| `security/` | Accepted findings of the image scan (`exceptions.yaml`) |
| `spikes/` | M0 experiments, one directory per spike with its own README; throw-away code, not delivered and not part of any release |
| `tests/` | Repository tests, add-on package tests, the negative collection of the query guard (`tests/guard/`) and the attack probes of the spikes |
| `docs/adr/` | Architecture decision records; status of each in `docs/spec/ENTSCHEIDUNGEN.md` |
| `docs/m0/` | Measurement records of the M0 spikes with raw data (background of deferred ADRs) |
| `docs/upstream/` | Change proposals of M0 for other platform modules (not pursued for the first release) |
| `docs/cra/` | Technical file (Cyber Resilience Act) |
| `schemas/` | Contracts owned by Data, such as the handover schema `papaia.data-handover/1` (see `schemas/README.md`) |
| `scripts/` | Repository checks run by `make lint` and the CI pipeline |
| `vendor/` | Pinned wheel of the shared platform kit, release 0.6.0 under MIT (see `kit.lock`), and the npm package of its browser tools (see `vendor/papaia-kit/js/kit-js.lock`) |

## Requirements

- Docker with Compose v2 (development environment)
- [uv](https://docs.astral.sh/uv/) for the Python tool chain (Python 3.12)
- `shellcheck`; `hadolint` is optional (the container image is used otherwise)
- `gitleaks` and `osv-scanner` for `make secrets` and `make vulns`

## One command per task

| Task | Command |
|---|---|
| Install the tool chain | `make bootstrap` |
| All checks, linters, type checks | `make lint` |
| Unit tests | `make test` |
| Store and migration tests against a throwaway PostgreSQL (Docker) | `make test-db` |
| Install and uninstall the add-on with a core checkout | `make test-core PAPAIA_CORE=<path>` |
| Build the image and run the add-on's compose file (Docker) | `make test-live` |
| Image rules: pins, versions, hardening (part of `make lint`) | `make check-images` |
| Build the image for amd64 and arm64, list, scan, pin | `make image-build image-sbom image-scan image-pin` |
| Push, sign and verify the pinned image (release; `docs/images.md`) | `make image-push image-sign image-verify` |
| Release round trip on a throwaway registry (Docker) | `make test-images` |
| Every check of the CI pipeline | `make ci` |
| Write the dev `.env` with random secrets and render the realm | `make dev-env` |
| Start PostgreSQL and Keycloak | `make dev-up` |
| Smoke test the running dev environment | `make dev-smoke` |
| Stop / stop and delete volumes | `make dev-down` / `make dev-reset` |
| Word check of the interface texts against the kit glossary | `make check-glossary` |
| Design check of the pages of `ui/pages.yaml`, both themes (Node 22) | `make design` |
| Handover schema digest against its pin | `make check-handover` |
| Shared corpus of injected instructions against Data | `make check-injection` |
| Generate / check the synthetic demo data of the test stack | `make demo-data` / `make demo-data-check` |
| Commit checks for a range | `make check-commits RANGE=<base>..HEAD` |
| List all targets | `make help` |

### Interface

The service `data` renders its pages itself, inside the frame of the shared
platform kit (`papaia_kit.ui`): stylesheet, script, symbols and fonts are the
kit's files of the vendored version, served under `/_kit/<version>/`; the
repository keeps no copy of them and defines no own value for a variable of
the kit. Every page carries the kit version in `<meta name="papaia-kit">`.
Templates use the kit's macros (`{% import "pk/components.html" as pk %}`,
`papaia_data/ui/templating.py`): every page is built from the kit's
components. The overview lists the datasets, the metrics (with their review
state as a badge) and the person's own analyses as cards, each with its
responsible person; the guided dialog shows its steps as a kit list, its
fields after pattern 2, the preview table in its own scroll container with the
evidence line, and confirmation and handover in the kit's dialog pattern,
drawn in the page so that every step works without script. `/_kit/specimen` shows the kit's reference
content in Data's frame for the kit's browser checks. Module switcher, name and logo of the
installation come from the platform catalog (`DATA_CATALOG_FILE`). The
navigation follows the person's role and every page checks it again on the
server:

| Group | Page | Roles |
|---|---|---|
| – | `/` Overview, `/help` Help with the terms of the kit glossary, `/_kit/specimen` the kit's specimen page | every Data role |
| Ask | `/ask` New question, `/projects` My projects, `/projects/{id}/steps/{step}` the guided dialog | every Data role (own projects only) |
| Metric catalog | `/catalog` | every Data role |
| Review | `/reviews` (`/review` moves there) | `data-reviewer`, `data-admin` |
| Administration | `/admin/integrations`, `/admin/settings`; the audit log is a row into the manager | `data-admin` |

Appearance and language are the person's platform settings; the frame's
forms lead to My area, where they are changed.

States and messages follow the kit, with its fixed texts in the person's
language (`papaia_data/ui/states.py`):

| Situation | Browser | Client or bearer request |
|---|---|---|
| Signed out | sign-in, then back to exactly the address asked for | `401 PK-AUTH-001` |
| Role missing | `403` "Kein Zugang" in the frame, with the contact point from `branding.contact` and the reference | `403 PK-ACCESS-001` |
| Unknown address | `404` "Nicht gefunden oder nicht erlaubt" in the frame, nothing of the object | `404 PK-ACCESS-001` |
| Refused frame form | message in three parts (what happened with its consequence, what to do, reference) in the frame | `422 PK-INPUT-001` |

A page without content yet shows one sentence saying what appears there (empty
state). Every page, state page and message passes the in-process
accessibility baseline (`apps/data/tests/a11y_baseline.py`: skip link first,
one `main`, named `nav`, one `h1`, no skipped heading level, language, title,
names of controls, no positive `tabindex`, no inline script or style, zoom
allowed) in both languages and both themes. Violations the browser audit may
accept below "serious" are listed with their ticket in `ui/a11y-known.yaml`;
the list is empty.

### Handover to Studio

Data hands a confirmed analysis version to Studio as a versioned reference
without data (`papaia.data-handover/1`, `schemas/README.md`); it has no
function to build, arrange or store dashboards itself.

| Route | What |
|---|---|
| `POST /api/v1/analyses/{id}/handover` with `{"version": n}` | Builds the object, checks it against `schemas/data-handover-1.json`, exchanges the session token of Data's interface for `papaia-studio` and sends it to Studio's `POST /api/v1/handover`; answers the address of the draft (`201`, or `200` with the first answer for a version handed over before) |
| `GET /api/v1/analyses/{id}/handover` | Whether the handover is offered (Studio in the platform catalog) and every handover of the analysis with its draft or Studio's refusal |

Only the person who made the analysis hands it over, only from a session of
Data's interface. The object's `return_url` is the way back:
`<DATA_PUBLIC_URL>/analyses/{id}/versions/{version}`. Studio refusing the
contract version answers `409 PK-CONTRACT-001`, a missing build right
(`STUDIO-BUILD-001`) `403 DATA-BUILD-RIGHT`, any other refusal of the right
`403 PK-ACCESS-001`, Studio not in the catalog or not reachable
`503 PK-UPSTREAM-001`; the analysis stays as it was in every case, and the
handover keeps Studio's code for the interface to show.

Build right: before the handover Data compares the person's roles with
`visible_for_roles` of Studio's switcher surface in the platform catalog
(`ui[]` id `studio`; an empty list admits everyone, no surface leaves the
decision to Studio). Without a matching role the handover answers
`403 DATA-BUILD-RIGHT` before anything is opened, exchanged or sent. The
comparison only decides what Data offers; Studio checks the right again.

Studio reads every chart of a dashboard from Data with the identity of the
person who views it, and reports where it uses a metric version:

| Route | What |
|---|---|
| `POST /api/v1/metrics/{id}/versions/{version}/query` with `{"dimensions": [...], "filters": [...], "limit": n}` | Reads exactly this metric version with the caller's exchanged token on the source; answers `metric` (`id`, `version`, `title`, `status`: `geprueft`, `ungeprueft` or `veraltet`), `dataset`, `data_class`, `as_of`, `columns`, `rows`, `evidence_url`, `latest_version` and `notices` (`ungeprueft`, `veraltet`, `neue_version`) |
| `POST /api/v1/usages` with `{"event": ..., "app": {"id", "title", "url"}, "metric": {"id", "version"}}` | Studio's gateway reports `created`, `version_changed`, `review_requested`, `review_decided` or `shared` for an app, with the token of the app's owner |
| `DELETE /api/v1/usages?app_id=<id>[&metric_id=<id>]` | The app was deleted in Studio; its usages go (`204`, also when nothing was there) |

- Each viewer is one call to the source with their own subject, so the
  numbers follow the viewer's rights and equal their direct query. A token
  for another audience answers 401, no right in the source 403
  `PK-ACCESS-001`, a withdrawn version 409 `DATA-VERSION-WITHDRAWN`. Nothing
  of a result is stored; decimals are sent as text.
- Studio keeps the bound version; `latest_version` above it lets Studio offer
  the newer one, and only the owner's action moves the app to it.
- `GET /api/v1/metrics/{id}/usages` lists the apps (`dashboards`) with title,
  owner and address for the metric's responsible person, reviewers and
  administrators; anyone else sees their own apps and a count. A metric
  version an app uses is not withdrawn (409 `DATA-METRIC-IN-USE`);
  `veraltet` stays possible.
- Only Studio's gateway (`papaia-studio-gateway`) reports usages; every report
  leaves one `papaia.audit/1` row with the correlation id.

### Proof report in the archive

The only write of Data to a source: the proof report of an analysis version,
stored in an archive (DAT-13). The report is a PDF made in memory, never on
disk, with the result table, the call that produced it (tools, dimension,
filters), the source with its version and the time of reading, the review
status of every metric version, the data class, the metric and analysis
versions, the acting person and the time of the report. Its numbers are read
afresh for the report, with the person's exchanged token.

| Route | What |
|---|---|
| `GET /api/v1/analyses/{id}/archive?version=n` | The archive targets offered for the version: catalog entries that declare `upload_document` as a write at most once and admit the version's data class |
| `POST /api/v1/analyses/{id}/archive` with `{"version": n, "target": "<catalog id>", "title": "...", "confirmed": true}` | Sent by the confirmation dialog once the person confirmed target and title; executes the analysis, renders the report and uploads it once with the person's token; `201` with the receipt (target, title, the archive's task id, SHA-256 and size of the report, time, correlation id) |

Only the person who made the analysis stores its report, only from a session
of Data's interface. Without `"confirmed": true` nothing is read and nothing
written. The archive makes the uploading person the owner and sets no share,
so with an archive without default shares nobody else finds the report.
Refusals: data class above the target `403 PK-CLASS-001` (the action is not
offered, nothing is read); no right to add documents `403 PK-ACCESS-001`
("Kein Schreibrecht im Archiv ..."); no answer in time `504 PK-UPSTREAM-001`
("Ablage unklar ...", never repeated: the report may be in the archive). This
release executes analyses that count documents of the archive or entries of
the collections (metric `count`, at most the source's own dimension, filters
`eq`, `ne`, `in` on it); any other analysis answers `422 PK-INPUT-001`.
Data classes (DAT-24): a dataset version is at least the class its source's
reading tool declares in the platform catalog (`data_class_max`), else 422
`DATA-CLASS-TOO-LOW`; without a class it takes that class, and a tool that
declares none counts as the highest class of the scale. "Kennzahl abfragen"
answers with `data_class`, never below the dataset's class. Values of a source
never go into a model call.

| Route | What |
|---|---|
| `GET /api/v1/analyses/{id}/export?version=n` | Whether the CSV export is offered: only up to the class the administration admits (`DATA_EXPORT_CLASS_MAX`, default `internal`) |
| `GET /api/v1/analyses/{id}/export/csv?version=n` | ZIP with `daten.csv` (UTF-8 with BOM, `;`) and `nachweis.txt`, from a fresh reading with the person's token, made in memory and never stored; "ungeprüft" in both files while a metric version is not reviewed; above the limit `403 DATA-CLASS-EXPORT`, nothing read |
| `GET /api/v1/definitions/export` | Every dataset and metric version in the exchange format `papaia.data-definitions/1`: no results, no connection data, only the `sub` of the responsible person, a digest per version; checked against a fixed field list before it leaves |

Every writing action of Data carries one class of the confirmation rules
(reversible, final, affects others) in `apps/data/write-actions.json`; the
proof report is final.

### Add-on

Data runs as an add-on of the platform core, with or without the other
modules. `deploy/papaia-addon/README.md` describes the installation, the
upgrade, backup and restore with the erasure journal;
[docs/betrieb-sicherung.md](docs/betrieb-sicherung.md) is the operator text
in German.

Each spike under `spikes/sNN-*/` names its own command to reproduce the
measurement in its README. Spikes are not delivered.

### Definitions

Datasets, metrics and analyses are named objects with a spoken id
(`^[a-z0-9-]{1,64}$`, starting with a letter or digit) and numbered versions. A
version never changes after it is stored; a change is a new version on top of
the latest one. The API
(`/api/v1/datasets`, `/api/v1/metrics`, `/api/v1/analyses`):

| Call | Result |
|---|---|
| `GET /api/v1/<kind>` | Latest version of every object; analyses: own only |
| `POST /api/v1/<kind>` | `id` plus content; creates version 1 (201) |
| `GET /api/v1/<kind>/{id}` | History: every version with its content |
| `POST /api/v1/<kind>/{id}/versions` | `base_version` plus content; the next version (201), or the latest one unchanged (200) |
| `GET /api/v1/<kind>/{id}/versions/{version}` | Exactly this version |
| `GET /api/v1/metrics/{id}/usages` | The caller's analysis versions that use the metric, with the metric version; other people's only as a count (`other_usages`) |
| `POST /api/v1/metrics/{id}/versions/{version}/review` | `{"status": "geprueft" \| "veraltet" \| "zurueckgezogen"}`; the version with its new status (200) |

- Datasets and metrics are written by `data-author` and read by every Data
  role. An analysis belongs to the person who made it; reading or changing it
  as anyone else answers 404, as for a missing one, and usages name it only to
  its maker. Known limit: analysis ids share one namespace, so creating an
  analysis with an id someone else already uses answers 409.
- A metric is one aggregate of `count`, `count_distinct`, `sum`, `avg`,
  `min`, `max` over a field its dataset version describes; filters are field,
  operator and value. There are no free expressions.
- Unknown fields, a field the dataset does not describe or an aggregate
  outside the list answer 422 `PK-INPUT-001`; nothing is stored.
- A `base_version` that is no longer the latest, or an id that exists,
  answers 409 `PK-CONFLICT-001`; nothing is overwritten.
- Every write, also a refused or failed one, leaves one `papaia.audit/1` row
  with the correlation id, the object as `<id>@<version>` and no content,
  written in the outbox of `data-db` in the same transaction as the write
  (see the add-on README, "Audit"). An unexpected failure answers 500
  `PK-INTERNAL-001` without details.
- Review status of a metric version: every version starts as `entwurf`.
  `entwurf → geprueft` needs `data-reviewer` and stores the reviewer
  (`reviewed_by`) and the time (`reviewed_at`); `geprueft → veraltet` needs
  `data-reviewer` or the responsible person and keeps the review;
  `data-admin` sets any other status to `zurueckgezogen`, unless a Studio app
  uses the version (409 `DATA-METRIC-IN-USE`). A step that does not
  fit the current status answers 409; a missing role 403 `PK-ACCESS-001`.
  The database refuses every other step as well.
- Four eyes: Data keeps no setting of its own and reads `approvals.four_eyes`
  from the platform catalog of the core (`DATA_CATALOG_FILE`, a
  change applies within 60 s). While it is `on` (profile `kritis` always, and
  whenever the catalog is missing or invalid) the creator's own review answers
  403 `DATA-REVIEW-SELF` and nothing changes. While it is `off` (the default
  in profile `standard`) a creator with `data-reviewer` may review the own
  version; it is marked `self_reviewed: true` (the interface shows "selbst
  geprüft") and its audit row carries `detail.selbstfreigabe: true`.
- The service applies the forward-only migrations of `data-db` at start; a
  changed migration or a database newer than the service stops the start.

### Metrics in the catalog

The manifest entry `data.metrics` (kind `rest`, audience `papaia-data`)
offers metrics as building blocks to the other modules of the platform. Its
operations read only and return names and definitions, never a value of a
source:

| Operation | Call | Result |
|---|---|---|
| `find_dataset` | `GET /api/v1/catalog/datasets?query=<text>` | Latest version of every dataset whose title or a synonym contains the text, without regard to case; at most 50, `truncated` tells when there are more |
| `list_metrics` | `GET /api/v1/catalog/datasets/{dataset_id}/metrics` | Latest version of every metric built on the dataset, with review status and allowed dimensions; 404 for an unknown dataset |

- The entry admits persons only (`identity: [person]`). A token without a
  person as subject, such as a service account's, answers 403
  `PK-ACCESS-001` before anything is read, and leaves one `papaia.audit/1`
  row with `result: denied`.
- Every Data role may call both operations; the rights check and its audit
  rows name the catalog id `data.metrics`.
- Parameters other than the declared ones, a missing, empty, padded or longer
  than 120 characters `query`, or a malformed `dataset_id` answer 422
  `PK-INPUT-001`.
- Running a metric and fetching its evidence follow with the query execution
  as further operations of this entry.

### Personal area

The module API for the personal area ("Mein Bereich", contract version 2 of
the kit, `apps/data/src/papaia_data/me/`) serves under `/api/v1/me`. The
personal area calls it with a person token exchanged for the audience
`papaia-data`; the session of Data's own interface and service accounts are
refused, and no Data role is required, so a person reaches their own data
whatever their roles are. The declaration is `personal_settings:` in
`deploy/papaia-addon/papaia-app.yaml` with the `exposes` entry `data.me`.

| Call | Result |
|---|---|
| `GET /api/v1/me` | The settings group `console` (start page of the interface) with its ETag |
| `PUT /api/v1/me/console` | Replace it; `If-Match` (412 `stale`, 428 without) and `Idempotency-Key` |
| `GET /api/v1/me/data/summary` | Counts: own projects, own definitions, own definitions in use ("Nicht löschbar, weil verwendet.") |
| `GET /api/v1/me/data/export` | Own projects with their questions, own definitions, settings; fresh sign-in (300 s) |
| `POST /api/v1/me/data/projects/erase` | Delete the own projects with their questions; fresh sign-in, `Idempotency-Key`, receipt |

- The person is the `sub` of the token. A request that names another person
  (`?sub=`) answers 403 `forbidden`.
- Definitions are never deleted: their versions stay, others build on them.
- A repeat with the same `Idempotency-Key` and body answers the first answer
  again (kept 48 hours); the same key with another body answers 409.
- Every write leaves one `papaia.audit/1` row with the correlation id and
  without values or questions.
- Before projects are deleted, one line per project goes to the erasure
  journal through the writer of the kit (`project:<id>`, the HMAC of the
  person, never the question). The journal is configured with
  `DATA_ERASURE_KEY_FILE`, `DATA_ERASURE_TARGET_DIR` and
  `DATA_ERASURE_LOCAL_DIR` (optional `DATA_ERASURE_MIRROR_DIR`), all three or
  none; without them (standalone) the deletion runs without a journal. If the
  journal cannot be written, nothing is deleted and the answer is 503.
- After a restore the module action `erasure-replay` deletes every project
  the journal names again, and the service refuses every request while its
  database is behind the journal (`apps/data/src/papaia_data/erasure.py`,
  `lifecycle.py`; `deploy/papaia-addon/README.md`, "Backup and restore").

### Inventory

`GET /api/v1/inventory` answers Data's part of the platform inventory in
`papaia.inventory/1` (schema of the kit): one item per metric, its latest
version, review state, responsible person, source catalog entry with the
reading operation, data class and day of creation. No content: no description,
synonym, field or filter value. Only `data-admin` reads it; a query string
answers 422. The document is checked against the kit's schema before it
leaves.

### Demo data of the test stack

`deploy/compose/test/` holds the synthetic data of the test stack: SQL Server
schema, rows and grants, archive documents and collection entries, all
invented and generated with a fixed seed (`make demo-data`). The metrics on
top are seeded over the API with `python -m papaia_data.demo`.
`deploy/compose/test/README.md` describes the files and the order of loading.

### Query guard

Every call of an SQL source (`sql_run_select`, `sql_query_table`) passes the
query guard (`apps/data/src/papaia_data/query/guard.py`) before any token
exchange and before it leaves Data. The guard is a module of its own that
imports nothing of the code that builds statements. It checks against the
shape of one dataset version (database, `schema.table`, columns with declared
type and role, measure, row limit):

- way a: exactly one `SELECT` with `TOP` at most the row limit plus one, one
  object of the dataset, dimensions, `YEAR`/`MONTH`/`DATEPART(quarter, ...)`
  on time columns, `COUNT(*)`, `COUNT` of a column (also `DISTINCT`) and
  `SUM`/`AVG`/`MIN`/`MAX` on the measure, and at least one aggregate;
  conditions of a column and typed literals only. Every node
  type of the parsed tree is on a positive list; the text must be the
  canonical rendering of its own tree. Comments, ODBC escapes, separators,
  variables, temporary objects, control characters and characters outside
  ASCII outside literals are refused in the raw text.
- way b: the structured arguments field by field (object, columns,
  operators, values of the column's type, limit); unknown fields are refused.
- A literal of another type than its column answers 422 `DATA-SQL-TYPE`,
  every other refusal 422 `DATA-SQL-GUARD`; nothing reaches the source. An
  error answer of the SQL source is `DATA-SQL-ERROR`; its text is never
  passed on.

The collection of refused cases (`tests/guard/negatives/`, more than 100
cases) runs directly against the guard and through the source gateway in
`make test`.

### Tasks ("Meine Aufgaben") and metric requests

Data is one of the task sources of "Meine Aufgaben"
(`apps/data/src/papaia_data/tasks/`, format `papaia.task-item/1` of the kit):

| Call | Result |
|---|---|
| `GET /api/v1/me/tasks` | `{"format": "papaia.task-item/1", "tasks": [...]}`: the calling person's open tasks |
| `GET /api/v1/me/tasks/summary` | `{"open": n, "overdue": 0, "revision": "..."}`; the revision changes with the list |
| `POST /api/v1/projects/{id}/metric-request` | The owner of the project asks for a metric: `{"dataset_id": ..., "metric_id": ...}` (`metric_id` optional, for an existing metric); the project waits for it |
| `POST /api/v1/metric-requests/{id}/refuse` | A recipient refuses the request: `{"reason": "..."}`, one line, at most 200 characters |
| `POST /api/v1/metrics` with `request_id` | A recipient creates the metric for the request; it must be on the requested dataset |

- The task routes take a person token of `papaia-me`, `flow-console` or
  `papaia-studio-gateway` only, and no query parameter. `flow-console` gets
  403 on every other route of Data, `papaia-me` on every route outside its
  module API and the task routes.
- Items: `kpi_review` for persons with `data-reviewer` (the latest version of
  every metric in `entwurf`; with four eyes on, not one's own version),
  `kpi_request` for the recipients of an open request, and
  `kpi_request_answered` for the requester once it ended, until the project
  is saved again. Items carry ids, names and the title; never a question.
- Recipients: the responsible person of the metric the request is about;
  otherwise the responsible person of the dataset while they hold
  `data-author`, and every `data-admin`. Data cannot list who holds a role, so
  the administrators always receive these requests as the fallback.
- When a request ends (created or refused), the project is open again at
  step 3 (`kennzahl`), with the new metric preselected after a creation.
- Every write leaves one `papaia.audit/1` row with the correlation id and the
  request id, never the reason.

### Proposal from a question

`POST /api/v1/suggest` with `{"question": "<text>"}` (1 to 500 characters,
no other field) turns a question into a proposal of one metric and one of its
dimensions. The model never proposes a query and nothing it answers is run:

1. Data asks the platform's model gateway with the alias `papaia-structured`
   (declared under `models.needs` of `data.console`) and its own module key.
   The request holds the question and the titles, descriptions and synonyms
   of the metrics the person may see (not withdrawn), with the names of their
   allowed dimensions; no value of a source, no technical name of a source,
   no fixed condition, no person.
2. The answer must be the suggestion document of
   `schemas/data-suggestion-1.json` (`kennzahl`, `dimension`, `enthaltung`)
   and nothing else. The ids are checked against the person's own list.
3. A valid proposal answers `state: proposal` with the metric version, its
   dataset, the dimension, the `query` the interface sends once the person
   confirms (the metric query route, built from the stored definition only)
   and an explanation in plain words. Every other outcome answers
   `state: manual` with the datasets to choose from by hand and `reason`:
   `abstained` (no fitting metric), `discarded` (unknown or invisible id,
   free text, SQL, extra fields) or `unavailable` (no model, an error, no
   answer within 20 seconds). No answer of this route carries a number.

- The schema goes to the gateway without its `pattern` fields, because not
  every provider takes them; Data checks the patterns in the answer. A gateway
  that answers a request with `response_format` with 400 or 502 is asked once
  more without it; the answer is checked the same way. At most two requests go to
  the gateway at the same time, for the whole service, on threads of their
  own; a request that waits for a slot holds no thread, so a slow gateway
  never takes the worker threads of source calls, Studio or the archive. The
  20 seconds hold for the whole answer, however slowly the gateway sends.
- Every request leaves one `papaia.audit/1` row (operation `suggest_metric`,
  effect `send`) with the outcome as fixed words in `detail.objects`
  (`outcome.proposal`, `outcome.abstained`, `outcome.discarded` with
  `reason.<word>`, `outcome.unavailable`); never the question, never the
  model's answer. The route takes the session of Data's own interface; every
  Data role may ask.
- Settings: `DATA_MODEL_URL` (default `http://litellm:4000/v1` in the add-on;
  empty switches suggestions off) and `DATA_MODEL_KEY_FILE` (in the add-on the
  file `/run/secrets/data-model.key`, which the one-shot `data-erasure-key`
  copies from the core's `PAPAIA_MODEL_KEY` in the add-on's `.env`; ADR 0027).
  Without an address or a usable key every
  question leads to the choice by hand; nothing else changes. Which model
  answers is the gateway's configuration of the alias, not Data's.
- The tests run against a scripted test model over HTTP and check its
  recording with the model suite of the kit (`apps/data/tests/test_suggest.py`).

### Guided dialog from a question to the handover

A person goes from a question to a dashboard draft in Studio on one page per
step, with forms only (no script, no SQL); the only text typed is the
optional question and the title. Steps, in this order, as named in the
address `/projects/{id}/steps/{step}`:

| Step | Page |
|---|---|
| `question` | The question as a quote; with a proposal its explanation and "Vorschlag übernehmen" or "Selbst auswählen"; without one "Vorschlag nicht verfügbar" or the choice by hand right below |
| `dataset` | "Worüber möchten Sie etwas wissen?": the datasets, with a search over titles and synonyms (text, no model) |
| `metric` | The metrics of the dataset, reviewed before draft before outdated, each with its status, the note on drafts and the dimension as a choice; without a metric "Kennzahl anfragen" (a metric request, see above) |
| `preview` | The numbers of the choice, read now with the person's own rights (nothing is kept), and the title |
| `confirm` | Overview; the confirmation saves the choice as the analysis of the project (its id is drawn at random at the first confirmation, never the project's id, so nobody can take it first; every confirmed change is a new version) |
| `handover` | "Dashboard in Studio bauen": the handover of the analysis version (see above); afterwards the link to the draft. Without build right in Studio the person stays here with the message "Sie dürfen in Studio keine Dashboards bauen. Ihre Eingaben sind erhalten." and the button "Baurecht anfragen" (also when Studio refuses with `STUDIO-BUILD-001`) |

The project ("Vorhaben", `data.projects`) keeps the reached step and the
selection (ids of dataset and metric version, the dimension, the outcome of
the proposal as a fixed word; never a value). Any step up to the reached one
can be opened again; a later one leads to the reached one; a changed choice
moves the reached step to the page after it, and going back and forth never
makes a second project. The handover stays reachable only while selection and
title are those of the confirmed analysis version; a change after the
confirmation, also through `PATCH`, leads back to the preview, and a `PATCH`
asking for `confirm` or `handover` beyond that is refused (`422`). "Meine Vorhaben" lists the person's projects with
step and state after a new sign-in; for anyone else a project does not exist
(`404`).

"Baurecht anfragen" posts to `/projects/{id}/build-request` (the owner's
project at the handover step, CSRF token only). Data exchanges the session
token of its interface for `papaia-studio` and sends one
`POST /api/v1/build-requests` with an empty object to the address Studio
declares in the catalog; without that operation part 2 of the message names
the contact point instead of the button. Studio answers `202` with `requested`
or `not_needed`; the page then shows the receipt. A refusal of Studio is shown
after pattern 8; the project is never changed. Every attempt leaves one
`papaia.audit/1` row (operation `request_build_right`, effect `send`) with the
project id, never the token.

The same rules as JSON:

| Route | What it does |
|---|---|
| `GET /api/v1/projects` | The caller's projects, most recently changed first |
| `POST /api/v1/projects` with `{title?, question?}` | A new project (with a question at `question`, else at `dataset`) |
| `GET /api/v1/projects/{id}` | One of the caller's projects |
| `PATCH /api/v1/projects/{id}` with at least one of `title`, `selection` (`dataset`, `metric`, `dimension` by id), `step` | The change; a step beyond what the selection allows, an unknown field or id and a dimension the metric does not allow answer `422 PK-INPUT-001` |

Every form carries the session's CSRF token; a form with another field or a
value that is not on the page is refused after pattern 8 and changes nothing.
Every write leaves one `papaia.audit/1` row (operations `ask_question`,
`save_project`, `create_project`, `update_project`) with the project id and
the reached step, never the question or the title; the proposal, the
analysis, the metric request and the handover leave their own rows.

### Hardening and foreign content

Every answer of the service passes one layer
(`apps/data/src/papaia_data/hardening.py`):

- An address longer than 8 KiB or a body larger than 1 MiB is refused with
  422 `PK-INPUT-001` before any route runs; validation errors of the
  framework answer in the same envelope, without the input.
- Every answer carries a content policy without `unsafe-eval` and without
  foreign sources (pages keep their own policy, everything else gets
  `default-src 'none'`), `nosniff`, `X-Frame-Options: DENY`, no referrer,
  `Cross-Origin-Opener-Policy` and `Cross-Origin-Resource-Policy`
  `same-origin`, HSTS and a permissions policy without devices.
- A token that lives longer than 300 s (`exp - iat`) is refused with 401,
  by bearer and at the sign-in; a token without the audience `papaia-data`
  is refused as well.

Foreign content (texts of sources, descriptions of catalog entries, answers
of a model) is data, never an instruction
(`apps/data/src/papaia_data/foreign.py`): it reaches a model only as a quoted
excerpt, a catalog description only while the entry has its approved content
hash, and an answer is read as text with its tool calls refused and its link
and image forms reduced to their label. `make check-injection` runs every case
of the shared corpus of the kit against this handling; the corpus is pinned
in `tests/injection/kit-corpus.sha256`. `tests/addon/test_hardening_package.py`
checks the add-on: no host port, not root, read-only, no capabilities,
`no-new-privileges`, placeholders only in `.env.example`, and the development
client with the password grant only in the development realm.

### Development environment

`make dev-up` starts PostgreSQL 18.3 and Keycloak 26.7.0 (the versions pinned
by the platform core) on `127.0.0.1` only. The realm `data-dev` contains four
synthetic users, one per role of Data: `mia.member` (`data-member`),
`anton.author` (`data-author`), `rita.reviewer` (`data-reviewer`) and
`adam.admin` (`data-admin`); the roles reach the token in the claim `roles`. Their password
is generated by `make dev-env` into the untracked `deploy/compose/dev/.env`.
Never expose this environment; it is a developer tool and not part of the
delivery (ADR 0023).

## Rights in customer results

Fidonis claims no rights in definitions or results that the module produces
for a customer, and makes no promise about whether generated content is
protected by copyright (OS-17).

## Contributing, security, license

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).
Published under the [MIT license](LICENSE); see [TRADEMARK.md](TRADEMARK.md)
for the use of the names.
