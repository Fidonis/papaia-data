# Contributing to papaia Data

## Before your first contribution

papaia Data is built under clean-room rules. Before you get write access, you
are listed in the rights register (`docs/provenance/rights-register.toml`).
Read the hard constraints in [docs/engineering.md](docs/engineering.md); every
contribution must meet them.

## Security vulnerabilities

Never in a public issue; see [SECURITY.md](SECURITY.md).

## Change workflow

1. Branch from `main` or the open milestone branch `releases/<x.y.z>`:
   `feat/`, `fix/`, `docs/`, `refactor/`, `test/`, `ci/`, `chore/` followed by
   a short name.
2. Write the acceptance test of the requirement first, then the
   implementation, and update `docs/spec/anforderungen.md` (requirement
   register) in the same change.
3. Commit in small steps with `git commit -s`.
4. `make ci` must be green locally; CI runs the same targets (see below).
5. Changes are squash-merged; the title becomes the commit message.

## Continuous integration

The pipeline is `.github/workflows/ci.yml`. Every job runs in a Python
container pinned by digest, installs the tools it needs with
`scripts/ci/install-tools.sh` (versions and SHA-256 pinned per architecture)
and then calls make targets only:

| Job | Commands |
|---|---|
| `lint` | `make lint` |
| `test` | `make test` |
| `licenses` | `make check-licenses-policy` |
| `discipline` | `make check-history`, `make check-commits RANGE=HEAD`, `make check-static`, `make check-handover`, `make check-injection` |
| `design` | `make design` |
| `secrets` | `make secrets` |
| `vulnerabilities` | `make vulns` |

The containers run as root; the last step of every job, whatever its outcome,
is `make ci-restore-owner`, which gives the checkout back to the runner's user
so that a later job on the runner itself can clean it.

- `make lint`: ruff, mypy `--strict`, yamllint, shellcheck, hadolint,
  foreign notices and names, root Markdown files and the
  license allowlist of this repository.
- `make check-licenses-policy`: every locked Python package against the
  shared license policy of the platform, with the exceptions in
  `license-exceptions.toml`; a seeded forbidden license must fail.
- `make check-history`: author and committer address in the company domain,
  sign-off of the author, no co-author lines and no denied terms in any commit
  message of the history.
- `make check-commits RANGE=HEAD`: DCO, rights register and Conventional
  Commits subjects of the history.
- `make check-static`: conformance static checks (code execution, query and
  scope building, model names) over `scripts/`, `deploy/` and the product
  code; exceptions only in `static-exceptions.toml`.
- `make check-handover`: the `handover` suite of the kit over
  `schemas/data-handover-1.json` against the pinned digest in
  `schemas/data-handover-1.sha256` (see [schemas/README.md](schemas/README.md)).
- `make check-injection`: the `injection` suite of the kit, every case of the
  shared corpus of injected instructions against Data's handling of foreign
  content (`apps/data/tests/injection_driver.py`), with the corpus pinned in
  `tests/injection/kit-corpus.sha256`; no case may fail or be skipped.
- `make secrets`: secret scan over the full history; `make vulns`: known
  vulnerabilities of the packages in `uv.lock`.
- `make design`: the design checks of the vendored kit (`pk-conform
  --design`, kit `contract/design-review.md`) over the pages of
  `ui/pages.yaml` in the light and the dark theme, at 1440 × 900, 390 × 844
  and reflow at 320 px, with the axe run. The console runs with the test
  doubles on `127.0.0.1` (`apps/data/tests/design_serve.py`); it walks one
  synthetic project to the handover, and its step paths stand for the row
  `/projects/{project_id}/steps/{step}` of the page list (`--samples`).
  `scripts/check_design.py` decides: a design finding passes only when
  `ui/design-known.yaml` lists it with the ticket of the page rebuild, a
  listed entry that no longer matches fails. `pk-conform` comes from the npm
  package `vendor/papaia-kit/js/papaia-kit-<version>.tgz` (SHA-256 in
  `vendor/papaia-kit/js/kit-js.lock`), unpacked to `.pk/` with
  `playwright-core` and `axe-core` from `scripts/design/package-lock.json`;
  no checkout of the kit and no secret. Needs Node 22 and npm locally
  (`DESIGN_PORT=` for another free port).

The workflow uses plain `run:` steps, the checkout action with `fetch-depth`
as its only input and no expressions, so that the same file runs on a hosted
runner and on a local runner. As long as this repository has no remote and no
hosted CI, a change is merged into a milestone branch, and a version is
tagged, only after a recorded green run of `.github/workflows/ci.yml` on
exactly that commit (commit, image digests, tool versions and result of every
job); the record is kept with the tag. The local runner needs network access
for the tool downloads, `uv sync` and the vulnerability database.

## Commit and title convention

[Conventional Commits](https://www.conventionalcommits.org/):
`<type>[(<scope>)][!]: <subject>` with the types `feat`, `fix`, `docs`,
`refactor`, `perf`, `style`, `test`, `ci`, `build`, `chore`, `revert`. The
subject is lowercase, imperative, without a trailing period, in English.

## Developer Certificate of Origin

Every commit carries a `Signed-off-by: Name <email>` trailer matching its
author ([DCO 1.1](https://developercertificate.org/)). The DCO certifies
origin; it is not a grant of rights. `make check-commits` rejects commits
without the trailer and commits by authors who are not in the rights register.

## Dependencies

The allowed licenses are listed in
[`license-allowlist.toml`](license-allowlist.toml); `make lint` fails for any
dependency (including transitive ones and every sandbox package set) whose
license is missing or not on the list. Check the license at the source, add the
dependency with version, license and source to
[`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) and justify it. Weak
copyleft (MPL-2.0, EPL-2.0, LGPL) only unmodified, dynamically linked and with
an ADR. GPL, AGPL, SSPL, BUSL, Elastic, FSL and licenses that forbid commercial
use are not accepted — also not for model weights.

## Code style

| Language | Tool |
|---|---|
| Python | `ruff check`, `ruff format`, `mypy --strict` |
| YAML | `yamllint --strict` |
| Shell | `shellcheck` |
| Dockerfile | `hadolint` |

## License of your contributions (inbound = outbound)

This project is published under the [MIT license](LICENSE). By submitting a
contribution you agree that it is licensed under the same license. No separate
CLA is required; the rights chain towards Fidonis GmbH is documented in the
rights register.

## Trademarks

"Fidonis" and "papaia Data" are trademarks of Fidonis GmbH; see
[TRADEMARK.md](TRADEMARK.md).
