# Images, versions and supply chain

How the images of the add-on are named, built, listed, scanned, signed and
verified (DAT-30, PLT-36, PLT-37). The rules are checked by `make check-images`
(part of `make lint`); the configuration is `deploy/images/images.toml`, the
tool `scripts/release_images.py`.

## What the add-on names

Every `image:` of `deploy/papaia-addon/docker-compose.yml` is

```text
${VARIABLE:-name:version@sha256:digest}
```

- a fixed version tag **and** the digest of the image index (amd64 and arm64);
  `latest`, `dev`, a branch name or a tag without a digest fail the check;
- the same value in `.env.example`, the same version in `papaia-app.yaml`
  (`version` for the image built here, `components[].version` for the others);
- no `build:`: the add-on runs released images only.

The development stack (`deploy/compose/dev/`) is not a delivery and is not
checked.

| Image | Variable | Source |
| --- | --- | --- |
| `ghcr.io/fidonis/papaia-data` | `PAPAIA_DATA_IMAGE` | built here (`deploy/images/data/Containerfile`, stage `service`) |
| `docker.io/library/postgres` | `PAPAIA_DATA_DB_IMAGE` | upstream, pinned |

An operator who mirrors the images sets the variables to the mirror's names
and keeps `:version@sha256:digest`; the digest is the same in every registry.

## How containers run

Every container runs with a read-only file system, `cap_drop: [ALL]`,
`no-new-privileges` and a numeric `user` other than 0, named in the compose
file (the image sets `USER 10001:10001` as well), or, deviation `owner`, as
the account of the core's configuration directory (`${UID:-1000}:${GID:-1000}`
from the core's `.env`), which may be root. Deviations are listed with
their reason in `deploy/images/images.toml`; the check fails on a deviation
that is not listed and on a listed one that no longer exists. A deviation of
the rule `capabilities` lists the capabilities, and `cap_add` must be exactly
that list.

| Service | Deviation | Reason |
| --- | --- | --- |
| `data-db` | starts as root; `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `SETGID`, `SETUID` | the PostgreSQL entrypoint hands the data directory and the socket directory to the postgres user (999) once and runs the server as that user |
| `data` | runs as the account of the configuration directory (`owner`) | the core binds the erasure journal `papaia-data.jsonl` of the backup target into `data`, a file of that account with mode 0600 (contract generation 14, ADR 0026) |
| `data-erasure-key` | starts as root; `CHOWN`, `DAC_READ_SEARCH` | one-shot, no network: copies the core's installation key `erasure-hmac` and `PAPAIA_MODEL_KEY` of the add-on's `.env` (both mode 0600 for the owner of the configuration directory) with mode 0400 for that account, hands it the volumes `data-keys` and `papaia-erasure`, and exits (ADR 0026, ADR 0027) |
| `data-audit-init` | starts as root; `CHOWN`, `DAC_OVERRIDE` | one-shot, no network: copies the audit client certificate the core issues for `papaia-data` (`infra/audit/clients/papaia-data`, the key mode 0600 for root or the owner of the configuration directory), all three files or none, for the account `data` runs as, and exits; `DAC_OVERRIDE` rather than `DAC_READ_SEARCH`, which opens `open_by_handle_at` (ADR 0024) |

`data-db` is read-only as well; it writes only to its volume and to the tmpfs
mounts `/tmp` and `/var/run/postgresql`.

No deviation can allow a host namespace or the namespace of another container,
an unconfined seccomp or AppArmor profile, a switched-off label, `privileged`,
devices, `group_add`, `sysctls`, or a mount of the runtime socket, the host root
or a host directory that holds the socket.

## Version

One version `X.Y.Z` per release: `version` in `deploy/papaia-addon/papaia-app.yaml`
(and the `papaia-data` component there), `version` in `apps/data/pyproject.toml`,
`papaia_data.__version__`, the image tag, the image label
`org.opencontainers.image.version` and the git tag `vX.Y.Z`
(`uv run --locked python scripts/release_images.py tag vX.Y.Z` checks the tag;
the release job runs it first).

## Build

```bash
make image-build     # amd64 and arm64 into dist/images/ (OCI archive, one layout per platform)
make image-sbom      # CycloneDX list per platform into dist/images/
make image-packages  # the fixed Debian packages (floors) in both lists
make image-scan      # the built image and every pinned image, amd64 and arm64; fixable "high" and "critical" fail (see Findings)
make vulns           # the lock file (osv-scanner)
make image-pin       # write the digest of the last build (or IMAGE_DIGEST) into the compose file and .env.example
make image-verify-pin # the compose file and .env.example pin the last build (or IMAGE_DIGEST)
make image-summary   # built reference, pin and manifest per platform, as Markdown
```

The build reads the inputs of `deploy/images/images.toml` only
(`pyproject.toml`, `uv.lock`, `apps/data/pyproject.toml` and `apps/data/src`;
`deploy/images/data/Containerfile.dockerignore` holds the same list) and
refuses to start when one of them, the Containerfile or its ignore file has
uncommitted changes. It is repeatable, so that the pinned digest can be rebuilt
from the tagged tree: bases pinned by digest, dependencies installed only with
their hashes, all file times fixed (`SOURCE_DATE_EPOCH=0`,
`rewrite-timestamp`), hash-based byte code only, account dates from
`SOURCE_DATE_EPOCH`, no attestation inside the index. The builder is part of
the result: CI uses the BuildKit named in `.github/workflows/images.yml`, and
another BuildKit version writes another image history. `make release-builder`
creates a builder with the same BuildKit (`BUILDKIT_IMAGE` in the Makefile, the
same digest; a test keeps both equal), so a local build gives the digest of the
CI build:

```bash
make release-builder
BUILDX_BUILDER=papaia-data-release make image-build
```

The pin is not an input, so writing it does not change the image.

The scanner (Trivy) and the signing tool (cosign) run as containers pinned by
digest, without capabilities and as the calling user, who owns the cache
(`TRIVY_CACHE`, default `~/.cache/papaia-data-trivy`), `dist/images/` and the
registry sign-in. `DOCKER_RUN_OPTS` adds options to these containers (for
example `--name` or `--network host`).

What the image holds (DAT-30-A5): the virtual environment with the locked
runtime dependencies and the package `papaia_data`, on the slim Python base.
No tests, no fixtures, no spikes, no development tools; uv stays in the build
stage, and nothing is installed at run time.

## Release

1. Set the version (manifest, `apps/data/pyproject.toml`,
   `papaia_data.__version__`, then `uv lock`).
2. `make image-build image-sbom image-scan`, then `make image-pin`. Commit.
3. `make release-check`: the release version, and no entry of
   `security/exceptions.yaml` without the security officer's countersignature
   (see [No release with a pending entry](#no-release-with-a-pending-entry)).
   The newest core release must accept the pinned third-party images: when its
   image list names a repository, it must name the pinned tag with the pinned
   digest, else that core refuses to install the add-on
   (`scripts/release_images.py core-list`, reads two public files of the core).
   Tag that commit `vX.Y.Z` on the default branch. The job `release` of the
   workflow `Images` refuses a tag whose commit is not on the default branch,
   a tag that is not the release version and a tree with a pending entry. It builds the archive again with
   `--verify-pin`, lists and scans it, and `make image-push` compares the digest
   once more before it issues the build that names `IMAGE_PUSH_PREFIX`
   (repository variable, read by the script from the environment). The digest
   the registry build reports is compared with the pin a second time.
4. `make image-sign` signs the index and every platform image and attaches the
   CycloneDX lists as attestations. The key and its passphrase come from the
   secrets `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` of the environment
   `release`; they are passed by name and never written anywhere.
5. `make image-verify` checks the signature and the attestations with the
   public key of the release (repository variable `COSIGN_PUBLIC_KEY`).

A digest that differs in the archive build fails the job before anything is
pushed: pin the new digest (step 2, from the CI build, see below) and tag again. If only the second
comparison fails, the image is in the registry under the version tag but not
signed; the job fails and names the tag to remove.

`make image-sign` and `make image-verify` use the reference
`uv run --locked python scripts/release_images.py sign-ref` prints:
`IMAGE_PUSH_PREFIX` must be `host[:port][/path]` in lowercase and is joined
with the image name and the pinned digest. A prefix of another shape stops the
target before the signing tool starts.

`make image-push` runs `make release-check` first, locally as in the job.

A test registry on the loopback interface takes the same steps with a test
key (it is refused as well while an entry is pending), for example `IMAGE_PUSH_PREFIX=127.0.0.1:<port>/unpublished make image-push`,
then `make image-sign` and `make image-verify` with
`COSIGN_FLAGS="--tlog-upload=false --allow-insecure-registry"`,
`COSIGN_VERIFY_FLAGS="--insecure-ignore-tlog=true --allow-insecure-registry"`
and `DOCKER_RUN_OPTS="--network host"`.

### Pin check on release branches

The job `images` of the workflow "Images" builds every push to a branch
`releases/**` and every pull request into one with the pin check
(`make image-build IMAGE_BUILD_FLAGS=--verify-pin`): a change of an image
input without a new pin fails at the change, not on the day of the tag. Other
runs (`main`, the nightly run, pull requests into `main`) build without it.
Every run writes the built reference, the pin and the manifest of each
platform into the step summary (`make image-summary`), also when the pin check
failed.

The release digest is the one of the CI build. A local `linux/amd64` build on
an arm64 workstation runs under emulation and gives another amd64 image, so
another index digest; only the arm64 half matches. To pin:

1. Push the branch of the change; the run of its pull request fails the pin
   check and names the built digest in the step summary.
2. `make image-pin IMAGE_DIGEST=sha256:<digest from the step summary>`, then
   `make image-verify-pin IMAGE_DIGEST=sha256:<the same digest>`: the compose
   file and `.env.example` name exactly that digest. Commit and push.
3. The next run of the pull request must pass the pin check. The pin is the
   last change before the merge; when an image input changes on the release
   branch in the meantime, pin again.

The build stage removes `uv_cache.json` from the dist-info of the vendored kit
(and its line in `RECORD`): uv writes the time of the install into it, which
gave every build of the same tree another digest.

### Before the first release: settings of the repository

The tag check is part of the workflow file of the tagged commit, so it is no
lock on its own. The repository owner sets, before the first release:

1. a tag rule for `v*`: only the release role creates, moves or deletes them;
2. the environment `release` with required reviewers, deployment limited to the
   protected `v*` tags, and `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` as its
   secrets only (not repository secrets);
3. the repository variables `IMAGE_PUSH_PREFIX` and `COSIGN_PUBLIC_KEY`.

### Signature and the public transparency log

`make image-sign` passes `--tlog-upload=false` (`COSIGN_FLAGS`): nothing is
written to the public transparency log, because an entry there would publish
the digest and the registry path of a private repository. Verification then
names the key and skips the log lookup (`--insecure-ignore-tlog=true`,
`COSIGN_VERIFY_FLAGS`; the signature itself is checked in full against the
public key).

**Open decision (repository owner, before the first release).** Keep the
default (nothing published, verification depends on the key alone) or write
the public log (`COSIGN_FLAGS=` and `COSIGN_VERIFY_FLAGS=` empty; publishes
digest and registry path of each signed image). Record the choice and its date
here; a change of the default is a change of the two variables in the
`Makefile` and of the test that fixes them.

Verifying a pulled image:

```bash
COSIGN_PUBLIC_KEY=<public key file> IMAGE_PUSH_PREFIX=<registry>/<path> make image-verify
```

or directly with cosign:

```bash
cosign verify --insecure-ignore-tlog=true --key <public key> <registry>/papaia-data@sha256:<digest>
cosign verify-attestation --insecure-ignore-tlog=true --type cyclonedx --key <public key> <registry>/papaia-data@sha256:<digest>
```

`make test-images` runs the whole round trip on a throwaway registry on
127.0.0.1 with a throwaway key: build, list, push, sign, verify, and a refused
verification with another key (`DATA_TEST_REGISTRY_NAME`,
`DATA_TEST_REGISTRY_PORT` choose container name and port).

## Findings

The scans run on every change, every night against the default branch and in
the release job, for the own image and every pinned image, each for amd64 and
arm64 (DAT-30-A3, PLT-36-A4, PLT-36-A9). The rule:

- A finding of severity "critical" or "high" **with** a fixed version fails the
  scan, unless an entry of `security/exceptions.yaml` allowed below covers it.
  A fixable finding published later fails the next nightly run.
- A finding of severity "critical" or "high" **without** a fixed version never
  fails the scan. It is listed in the report and reviewed every month
  ([Monthly review](#monthly-review)).
- "medium", "low" and "unknown" are counted, not gated.

`make image-scan` lets the scanner (Trivy) write its complete JSON report per
image and platform: every severity, fixed and not fixed, with no severity
filter, no `--ignore-unfixed` and no ignore file. `scripts/scan_gate.py` then
decides over all reports of the run and exits 1 when a finding fails or an
entry breaks its rules (2 when a report cannot be read).

### Report

Every run writes to `dist/images/scan/`:

- one JSON report per image and platform, for example
  `papaia-data.linux-amd64.json` and `postgres-16.16.linux-arm64.json`;
- `no-fix.txt`: one line per "critical" or "high" finding without a fix:
  image (name, version and digest), platform, id, package, installed version,
  severity and, for a package found in a file of the image (a Go binary, a
  Python package), that file;
- `summary.md`: per image and platform the number of failing, excepted and
  unfixed findings and of "medium", "low" and "unknown" ones.

The workflow `Images` keeps the directory as the artifact `image-scan-reports`
for 90 days, also when the scan fails, and writes `summary.md` to the
step summary of the run. The gate decides each finding per location: the same
id, package and version in two files of an image are two findings, and an
entry scoped by `paths` to one of them leaves the other one failing. A report
must name the architecture it was taken for, and it must be the scanned
platform. The output names failing, excepted and unfixed findings
by id, package and versions; titles and descriptions of the report are never
printed.

`make scan-gate-selftest` runs the seeded reports of
`scripts/tests/fixtures/scan/` through the gate on every change, before the
build: the report with a fixable "critical" and "high" finding must fail it
(exit 1, both named), the report with unfixed ones must pass and list both in
`no-fix.txt`. A gate that stopped gating fails this step.

### Exceptions

`security/exceptions.yaml` is checked by `make check-images` (part of
`make lint`) and again by the gate; an entry that breaks its rules waives
nothing and fails the run. No entry may cover only findings without a fix:
such findings are listed in the report instead.

**Own image.** A finding of the own image with a fix is not excepted; it is
fixed (see [Fixed packages of the own image](#fixed-packages-of-the-own-image)).
The form for the own image is unchanged (`id`, `paths` or `purls`, `statement`,
`expired_at` at most 90 days ahead) and holds for the own image only; there is
no such entry today.

**Third-party image.** A fixable finding of a pinned upstream image whose
distribution already ships the fix, but whose upstream image is not rebuilt
yet, may be excepted for at most 14 days, one entry per finding and package:

```yaml
  - id: CVE-2026-124851
    image: "docker.io/library/postgres:16.16-trixie@sha256:<pinned digest>"
    package: libzstd1
    statement: >-
      Debian ships the fix (...) in trixie-security only; the tag
      postgres:16.16 points to sha256:<current digest> (checked 2026-11-25),
      the pinned digest, and that image carries 1.5.7+dfsg-1 on linux/amd64
      and linux/arm64 ...
    added: 2026-11-25
    expires: 2026-12-09        # at most 14 days after added
    countersignature: pending  # "signed YYYY-MM-DD" once the security officer signed
```

**Statement (R1).** The statement proves the upstream state: it names the
checked tag, the digest that tag points to with the date of the check, and the
platforms scanned. "Not rebuilt yet" without the tag's current digest and date
is not enough.

**Weekly check of the tags (R1).** While entries exist, the job `upstream` of
the workflow `Images` runs every Monday (`make image-upstream`). It resolves the
tag of every pinned third-party image that an entry names from the registry
index (anonymous, no credentials, no image download) and fails, naming the tag,
the pinned digest and the digest the tag points to now, when they differ. A
moved tag is re-pinned within 3 working days: pin the new digest, scan both
platforms, delete the entries the new digest no longer needs. A re-pin never
extends a term: an entry carried over to the new digest keeps its `added` and
`expires`; any other new entry needs a new submission to the security officer.

**No release with a pending entry (R2).** A pending entry holds on milestone
branches: the scan gate accepts it. A release does not: `make release-check`
and the step of the job `release` that checks the tag
(`scripts/release_images.py tag`) exit 1 while any entry has
`countersignature: pending` or no countersignature, and name the id, package
and image of each such entry. An entry of the own image has no
countersignature and therefore always stops a release.

The check refuses an entry without a digest, with a digest the add-on does not
pin, with a longer term, with an unknown field or with `added` in the future;
an expired entry fails the run. The entry holds for exactly that digest (both
platforms; the statement names them) and package, never for the own image or
another digest. When upstream publishes a rebuilt image, move to it (version
and digest in the compose file, `.env.example` and the manifest) within 3
working days and delete the entries; name that in the monthly review if it happens before the expiry.
A new digest needs new entries.

Every entry needs the security officer's countersignature (P7). Entries are
listed for it in the P7 list of the acceptance report; until then they hold as
approved by the maintainers with the countersignature pending.

State of 0.1.0 (scanned 2026-11-25 and 2026-11-27, linux/amd64 and
linux/arm64 alike): `postgres:16.16` is pinned to
`sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a`, the
index the tag points to on 2026-11-27 and the one the platform core pins. It
is the rebuild of 2026-11-24 (Debian 13.8), re-published by upstream with a
rebuilt linux/riscv64 image only: its linux/amd64 and linux/arm64 manifests are
those of `sha256:07abc3f43c9395b0bdbbab36bc25ddb0e8d83cd4fcafb5fb7d6abe14ff156dd8`,
pinned on 2026-11-25, and the scan of both gives the same findings. It carries
the fixed Kerberos client libraries and `zlib1g`; the entries for the earlier
digest are deleted. It keeps 28 fixable "high" or "critical" findings:
CVE-2026-124851 in `libzstd1` and `zstd` (1.5.7+dfsg-1; the fix
1.5.7+dfsg-1+deb13u1 is in trixie-security only) and 26 in the Go standard
library inside `gosu` (go1.24.6). Their entries were countersigned on
2026-11-25 under the security officer's pre-approval for these bytes, carried
over to the re-published index with `added`, `expires` and the
countersignature unchanged; they end on 2026-12-09. On 2026-11-29 the tag
still pointed to the pinned index and the scan of both platforms gave the same
findings, so there was no fixed digest to move to: the 28 entries are renewed
as a new submission (`added` 2026-11-29, `expires` 2026-12-13), which the
security officer countersigned on 2026-11-30 (`signed 2026-11-30`). On
2026-12-04 the scan of both platforms also reports CVE-2026-107494 and
CVE-2026-124709 (DSA-6682-1) in `libssl3t64`, `openssl` and
`openssl-provider-legacy` (3.5.9-1~deb13u1; the fix 3.5.10-1~deb13u1 is only
in trixie-security): six entries of a new submission, added 2026-12-04,
ending 2026-12-18, countersigned on 2026-12-04.
On 2026-12-07 the tag still points to the pinned index (local run of make
image-upstream on main 8d3d60104adb) and the scan of both platforms gives the
same findings (run 47813938107): all 34 entries are renewed as one new
submission (`added` 2026-12-07, `expires` 2026-12-21), countersigned by the
security officer on 2026-12-07.

On 2026-12-30 the tag points to
`sha256:8c56a5f8982cf54400049fdfa1887ac6c3894f9a3c2e1c96646a69a7b9751084`,
the index the platform core pins; `make image-upstream` fails until the add-on
follows it, so the pin moves there. The scan of both platforms no longer
reports the findings in zstd and OpenSSL; the 34 entries of the earlier digest,
which ended on 2026-12-21, are deleted. `gosu` is still built with go1.24.6: 26
findings of its Go standard library stay and four are new (CVE-2026-97044,
CVE-2026-97048, CVE-2026-97049, CVE-2026-97053, in `net/http` and `mime`, which
`gosu` does not use). These 30 entries are a new submission (`added`
2026-12-30, `expires` 2027-01-13), countersigned on 2026-12-30. The release of
that day named the digest by the tag `16.16`, under which the core still lists the
earlier digest, so the core refused the add-on. Since 0.1.2 the pin and the entries
name the same digest by the tag `16.16-trixie`, as the core does; the entries
were countersigned again on 2026-12-30.
The scan of that day lists 86 findings of `postgres:16.16` without a fix in
`no-fix.txt`. The base of the own image moves to the current digest of its tag
on the same day, which carries every fix of the table below; its 53 high
findings without a fix are listed.
The 90-day entries of earlier releases covered findings without a fix, or
covered fixable findings of `postgres:16.16` by package for every image; they
are removed.

### Fixed packages of the own image

When the newest digest of the pinned base tag carries the fix, the base moves
to that digest (tag unchanged). Until it does, the stage `service` of the
Containerfile installs exactly the fixed version of the affected packages from
the Debian archive, with the signature checks of apt on (`make check-images`
refuses `apt-get install` without `name=version` and `--no-install-recommends`,
any switch that turns the signature checks off or allows a downgrade, a
whole-system upgrade, and a step that leaves the package lists behind). Each
such package has a floor in `deploy/images/images.toml` (`[[package]]`: name,
first fixed version, finding); `make image-packages` reads the CycloneDX lists
of both platforms and fails on an older version or a missing package. The step
goes when the base digest carries the fix; the floor stays.

| Package | Floor | Finding | Carried by |
| --- | --- | --- | --- |
| `libzstd1` | `1.5.7+dfsg-1+deb13u1` | CVE-2026-124851 | base digest (checked 2026-12-30) |
| `zlib1g` | `1:1.3.dfsg+really1.3.1-1+deb13u1` | CVE-2026-85091 | base digest (checked 2026-12-30) |
| `libssl3t64` | `3.5.10-1~deb13u1` | DSA-6682-1 (CVE-2026-107494, CVE-2026-124709) | base digest (checked 2026-12-30) |
| `openssl` | `3.5.10-1~deb13u1` | DSA-6682-1 (CVE-2026-107494, CVE-2026-124709) | base digest (checked 2026-12-30) |
| `openssl-provider-legacy` | `3.5.10-1~deb13u1` | DSA-6682-1 (CVE-2026-107494, CVE-2026-124709) | base digest (checked 2026-12-30) |
| `libc6` | `2.41-12+deb13u6` | CVE-2026-136270 | base digest (checked 2026-12-30) |
| `libc-bin` | `2.41-12+deb13u6` | CVE-2026-136270 | base digest (checked 2026-12-30) |
| `passwd` | `1:4.17.5-0+deb13u1` | CVE-2026-150246 | base digest (checked 2026-12-30) |
| `login.defs` | `1:4.17.5-0+deb13u1` | CVE-2026-150246 | base digest (checked 2026-12-30) |

### Monthly review

On the first working day of each month a maintainer reads `no-fix.txt` of the
latest run of `Images` on the milestone or the default branch, rebuilds the own
image or re-pins an upstream image where a fix has appeared (the finding then
fails the scan until that is done), removes third-party entries that are no
longer needed, and adds a row to this table. The first review is due on
2026-12-01.

| Date | Run | Counts per image | Actions |
| --- | --- | --- | --- |
