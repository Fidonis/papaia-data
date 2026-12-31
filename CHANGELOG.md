# Changelog

All notable changes to papaia Data are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- While papaia Studio is installed, `data` joins the internal network Studio
  offers other modules (`networks.join_addons`, optional), so that Studio's
  gateway can read figures of Data and the handover to Studio has a path (#13).
  Without Studio nothing changes. The add-on now requires contract generation
  22 (core 1.13.0 or later).

### Changed

- The add-on builds on papaia-kit 0.6.0 (commit a4323c7, GitHub release v0.6.0)
  instead of the first release of the kit (#19). Data reads a platform catalog
  that holds `widgets`, which the earlier reader refused as a whole. The frame
  follows the kit: every row of the navigation carries a symbol, and the footer
  ends with the releases of the platform and of Data.

### Fixed

- On an installation without an erasure journal at the backup target, the
  default of the core, `erasure-replay` now applies the module's own copy of
  the journal instead of refusing (#12): the service `data` carries the label
  `de.fidonis.erasure.local-copy: "1"`, the core passes
  `PAPAIA_ERASURE_TARGET=none`, and the row on standard output says whether the
  copy was `complete`, `behind` or `missing`. The stored journal position that
  only rises stays open; it needs a change in papaia-kit
  (Fidonis/papaia-kit#115).
- A stop or start of an add-on, or a newly approved caller, no longer ends a
  reading with `source_changed_while_reading` and no longer locks an approved
  description (#7): both are bound to the approval hash of a catalog entry, the
  entry without `state` and `azp`. Data computes it until papaia-kit brings
  `approval_hash` (Fidonis/papaia-kit#71). Definitions and evidence keep naming
  the full `content_hash` of the entry.

## [0.1.2] - 2026-12-30

### Fixed

- The add-on installs again: 0.1.1 pinned the rebuilt PostgreSQL image as
  `postgres:16.16`, a tag under which the core lists the earlier digest, so
  `papaia-ctl addon upgrade` refused the add-on. The pin names the
  same image by the tag `16.16-trixie`, as the core does. The image, its
  findings and the end of its exceptions (2027-01-13) are unchanged; the
  exceptions were countersigned again under the new name on 2026-12-30.
- `make release-check` fails when the newest core release would refuse a pinned
  third-party image.

## [0.1.1] - 2026-12-30

### Fixed

- The sign-in to Data's own interface works on cores with contract generation
  18 and later (#11): the manifest declares the sign-in addresses of
  `papaia-data-ui` (`client_addresses`: `/auth/callback`, and `/` after the
  sign-out). Without them the core registered no address and the identity
  service answered `invalid_redirect_uri`.
- Suggestions work with a provider that refuses `pattern` in the schema of an
  answer (#15): the schema of `response_format` no longer carries the patterns,
  Data checks them in the answer as before. A gateway that answers a request
  with `response_format` with 502 is asked once more without it, as after 400.
- A person without a session is led to the sign-in again (#16): every page,
  `/` included, and every API call without a valid token ended with HTTP 500,
  because the audit row of the refusal named no `sub`, `identity_kind` or
  `azp`, which the audit format requires of an `operation`. Pages redirect to
  `/auth/login?next=<page>`, the API answers 401, and the refusal is recorded
  as `login_failed` with the operation and the error code.
- "New question" works again (#14): `POST /ask`, every step of the guided
  dialog and `POST /api/v1/suggest` ended with HTTP 500, because their audit
  rows carried `outcome`, `reason` or `step` in `detail`, which the audit
  format does not know. The fixed words now stand in `detail.objects`
  (`outcome.discarded`, `reason.not_visible`, `step.dataset`). The tests of
  the routes check every audit row against the schema, as the outbox does.
- An id that starts with a hyphen (`POST /api/v1/datasets/-1/versions`) is an
  invalid input and answers 422; the audit format takes no such id, so the
  request ended with HTTP 500.

### Security

- The image of `data` moves to the current digest of its base
  `python:3.12.16-slim-trixie`. It carries the fixes of CVE-2026-136270
  (`libc6`, `libc-bin`) and CVE-2026-150246 (`passwd`, `login.defs`) and every
  package the Containerfile installed from the Debian archive before, so that
  step is gone. The floors in `deploy/images/images.toml` hold all nine
  packages.
- `postgres:16.16` is pinned to the rebuilt image
  `sha256:8c56a5f8982cf54400049fdfa1887ac6c3894f9a3c2e1c96646a69a7b9751084`,
  to which the tag points on 2026-12-30: the scan of both platforms no longer
  reports the findings in zstd and OpenSSL. The 34 exceptions of the earlier
  digest ended on 2026-12-21 and are deleted. For the Go standard library of
  `gosu` 30 exceptions are a new submission, added 2026-12-30 and ending
  2027-01-13, countersigned on 2026-12-30.

## [0.1.0] - 2026-12-05

### Security

- The add-on requires contract generation 20 of core 1.10.1
  (`requires.addon_api: [20]`, `papaia_compat: ">=1.10.1"`). Core 1.10.0
  writes neither the allow list of the audience `papaia-data` nor the audit
  client certificate of `papaia-data` before `up`, so Data ran there without
  releasing a client and without delivering an audit row; that core now
  refuses the add-on instead.
- Data delivers its audit rows to `papaia-audit` in the stack (#5). The rows
  stayed in the outbox of `data-db`: the bundle set no certificate and did not
  reach `papaia-audit`, and `papaia-audit` takes only certificates of its own
  ingest CA. `data` now presents the audit client certificate the core issues
  for the source `papaia-data`, read from the folder `DATA_AUDIT_CLIENT_DIR`
  at each delivery and again when it changes, and checks the server against
  `ca.crt` of that folder; `DATA_AUDIT_CERT_FILE`, `DATA_AUDIT_KEY_FILE` and
  `DATA_AUDIT_CA_FILE` are gone. Missing or unusable files no longer stop the
  start: the rows wait in the outbox, and the log names the cause. The new
  one-shot `data-audit-init` copies the core's folder
  `infra/audit/clients/papaia-data` for the account of `data` before every
  start (all three files or none, root with `CHOWN` and `DAC_OVERRIDE`, no
  network; the volume `data-audit-client` is never backed up), and the
  manifest attaches `papaia-audit` to `data-net` (ADR 0024, amendment).
- The add-on passes the erasure journal gate of core 1.10.0 (contract
  generation 14, ADR 0026): its compose file mounts nothing of the backup
  target any more, which the core refuses even with `--force`. With its
  profile `lifecycle` the core creates `erasure-journal/papaia-data.jsonl`
  (mode 0600, the account of the configuration directory) and binds that one
  file into `data`, the service of `erasure-replay` and of the personal-area
  entry, so `data` reaches no other module's journal and no `epoch`. `data`
  runs as that account (`UID` and `GID` of the core's `.env`, deviation
  `owner` of the image rules); `data-erasure-key` hands it the key copy and
  the volumes `data-keys` and `papaia-erasure`. The prompt `PAPAIA_BACKUP_DIR`
  is gone. `make test-live` now starts the add-on with such a bound journal.
- The add-on starts under Docker Compose 5.6 and 5.7 again, with `data`
  still read-only and its model key still a file (ADR 0027). Compose refused
  the secret `data-model-key` taken from the environment variable
  `PAPAIA_MODEL_KEY` for a read-only service ("`file` is the sole supported
  option"). The compose file has no secret any more: the one-shot
  `data-erasure-key` reads `PAPAIA_MODEL_KEY` from the add-on's `.env`
  (read-only bind, no network) and writes it with mode 0400 for the account
  of `data` into the new volume `data-model-key`, which `data` mounts
  read-only at `/run/secrets`; the path `/run/secrets/data-model.key`, the
  variable `DATA_MODEL_KEY_FILE` and the image stay as they were, and the key
  is in no container's environment. The volume is never backed up.
  `make test-live` keeps the add-on's `.env` where the core does and checks
  the key file.
- Release branches check the image pin at the change: the workflow "Images"
  builds every push to `releases/**` and every pull request into one with
  `--verify-pin`, and every run writes the built reference, the pin and the
  manifest of each platform into the step summary (`make image-summary`).
  `make image-pin IMAGE_DIGEST=...` pins the digest of the CI build and
  `make image-verify-pin` checks it; a local amd64 build under emulation does
  not give the release digest (`docs/images.md`).
- The image build is repeatable again: uv wrote the install time into
  `uv_cache.json` of the vendored kit, so every build of the same tree gave
  another digest; the build stage removes the file and its `RECORD` line.
- A local build gives the digest of the CI build: `make release-builder`
  creates a builder with the BuildKit of the workflow "Images"
  (`BUILDKIT_IMAGE` in the Makefile, pinned by digest; a test keeps it equal
  to the workflow's), since another BuildKit version writes another image
  history. `BUILDX_BUILDER=papaia-data-release make image-build` then builds
  the image to pin (`docs/images.md`, "Build").
- The image scan blocks on fixable findings and reports the rest. Trivy writes
  its complete JSON report per image and platform; `scripts/scan_gate.py`
  fails on every "critical" or "high" finding with a fixed version and lists
  those without one in `no-fix.txt`, the output and the step summary (artifact
  `image-scan-reports`, 90 days). A fixable finding of a third-party image can
  be excepted only for its pinned digest and one package, for at most 14 days,
  countersignature pending until signed; an expired or wider entry and an
  entry that covers only findings without a fix fail the run. The workflow
  "Images" runs seeded reports through the gate on every change
  (`make scan-gate-selftest`). Entries for findings without a fix are removed;
  `docs/images.md` gains the monthly review of `no-fix.txt`.
- `postgres:16.16` is re-pinned to the rebuild of 2026-11-24
  (`sha256:07abc3f43c9395b0bdbbab36bc25ddb0e8d83cd4fcafb5fb7d6abe14ff156dd8`,
  Debian 13.8), which carries the fixed Kerberos client libraries
  (1.21.3-5+deb13u2) and `zlib1g` (1:1.3.dfsg+really1.3.1-1+deb13u1); the 57
  entries for them are deleted. The new digest keeps CVE-2026-124851
  (`libzstd1`, `zstd` 1.5.7+dfsg-1, the fix is in trixie-security only) and 26
  findings of the Go standard library inside `gosu` (go1.24.6) on amd64 and
  arm64; their entries name the new digest, keep `added` 2026-11-25 and
  `expires` 2026-12-09, are countersigned by the security officer and state
  the checked tag, its digest and the date of the check.
- `postgres:16.16` follows the re-published tag to
  `sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a`,
  the index the platform core pins. Upstream rebuilt only the linux/riscv64
  image; the linux/amd64 and linux/arm64 manifests are those of the previous
  pin, and their scan gives the same findings. The 28 entries name the new
  digest and keep `added`, `expires` and the countersignature; no entry is
  added, the scan gate is unchanged.
- The 28 exceptions for `postgres:16.16` are renewed before they end on
  2026-12-09: on 2026-11-29 the tag still points to the pinned index and the
  scan of linux/amd64 and linux/arm64 gives the same fixable findings, so no
  fixed digest exists to move to. The entries are a new submission to the
  security officer (`added` 2026-11-29, `expires` 2026-12-13, the longest
  term), which the security officer countersigned on 2026-11-30
  (`signed 2026-11-30`); `make release-check` and the tag check pass.
- No release with a pending exception: the tag step of the release job and
  `make release-check` (run by `make image-push`) exit 1 while any entry of
  `security/exceptions.yaml` lacks the countersignature `signed YYYY-MM-DD`,
  and name its id, package and image. The scan gate of milestone branches
  still accepts pending entries.
- Weekly check of upstream tags: the job `upstream` of the workflow "Images"
  (`make image-upstream`, Mondays) resolves the tag of every excepted
  third-party image from the registry index, anonymously, and fails naming
  the tag, the pinned and the current digest when the tag has moved; a re-pin
  follows within 3 working days (`docs/images.md`).
- The image carries the fixed Debian packages `libzstd1` 1.5.7+dfsg-1+deb13u1
  (CVE-2026-124851, high) and `zlib1g` 1:1.3.dfsg+really1.3.1-1+deb13u1
  (CVE-2026-85091, high) on amd64 and arm64. The pinned base digest of
  `python:3.12.16-slim-trixie` carries neither, the newest digest of the tag
  not the zstd fix, so the stage `service` installs exactly these two versions
  from the Debian archive with the signature checks of apt on. The new floors
  in `deploy/images/images.toml` and `make image-packages` (workflow "Images")
  fail on an image with an older version; `make check-images` holds every
  `apt-get install` of the Containerfile to exact versions with the signature
  checks on. The zlib exception now holds for `postgres:16.16` only.
- The image carries the fixed Debian packages `libssl3t64`, `openssl` and
  `openssl-provider-legacy` 3.5.10-1~deb13u1 (DSA-6682-1: CVE-2026-107494
  and CVE-2026-124709, high) on amd64 and arm64: no digest of the base tag
  carries them yet, so the same step installs exactly this version, with a
  floor for each package in `deploy/images/images.toml`.
- The exception entries of `postgres:16.16` cover CVE-2026-107494 and
  CVE-2026-124709 in its OpenSSL packages (3.5.9-1~deb13u1, DSA-6682-1,
  QUIC only) until 2026-12-18, countersigned on 2026-12-04: Debian ships the
  fix 3.5.10-1~deb13u1 in trixie-security only, and the tag still points to
  the pinned index.
- Data's own sign-in takes the realm roles from `realm_access.roles` of the
  session token when the token has no flat `roles` claim, as with Keycloak's
  default scopes on `papaia-data-ui`; before, every person of the interface
  got 403. The flat claim wins when both are there, the same limits apply, and
  bearer tokens are unchanged: the check chain reads the flat claim only.

### Dependencies

- papaia-kit 0.1.0 as released: the files of the kit's GitHub release v0.1.0
  (tag on commit `b0d9d81`, `SOURCE_DATE_EPOCH` 1795884962), wheel and npm
  package copied unchanged with the digests of its `SHA256SUMS` (`kit.lock`,
  `vendor/papaia-kit/js/kit-js.lock`). It replaces the earlier builds of the
  same version number. Against the last build before the tag, the release
  names the connection registry of the platform papaia-connect (error codes
  `CONNECT-*` instead of `CONNECTIONS-*`) and registers the workplace module in its
  naming register and module codes (`WORK-*`). Visible in the console: quotes,
  such as the question on the question page, are indented with a start border;
  the light/dark switch names the appearance it turns on ("Dunkler
  Modus"/"Dark mode" while light shows, "Heller Modus"/"Light mode" while dark
  shows, also when the system setting is followed); the mobile menu button
  reads "Menü"/"Menu" next to the menu symbol. The commit check of the kit
  gains an optional start boundary; without a `commit-boundary.toml` it checks
  the same commits as before.
- The check of `data.handovers.studio_code` follows the kit's list of modules
  again (migration `0011_module_codes.sql`): it takes `CONNECT-*` and `WORK-*`
  and no longer `CONNECTIONS-*`, so a code of Studio's answer that the kit
  calls well formed is never refused by the database.
