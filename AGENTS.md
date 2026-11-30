# Repository guide

papaia Data is the analytics module of the papaia platform: checked datasets, metrics, charts and
dashboards, read with the rights of the signed-in person and delivered as a papaia add-on.

Start with [CONTRIBUTING.md](CONTRIBUTING.md) (workflow, checks, conventions), the hard constraints
in [docs/engineering.md](docs/engineering.md) and the decision records in [docs/adr/](docs/adr/).

## Commands (`make help` lists every target)

- `make bootstrap`: install the Python dependencies.
- `make lint`: linters, type checks and repository checks (licences, glossary, root files, links).
- `make test`: unit tests of the service, the repository checks and the add-on package.
- `make ci`: every check of the CI pipeline.

## Layout

`apps/data/` the service; `deploy/` add-on, image, development and test stacks; `schemas/` the
handover schema; `scripts/` checks and release scripts; `docs/` documentation; `spikes/` spikes.

## Conventions

Conventional Commits in English, each commit signed off (DCO, `git commit -s`) by a person in the
rights register (`docs/provenance/rights-register.toml`); dependencies only under the licence
allowlist (`make check-licenses`); interface texts after the glossary (`make check-glossary`).
