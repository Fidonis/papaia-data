# Engineering Reference — papaia Data

> Read this document before making any change to this repository. It collects
> the constraints every contribution must meet, the repository layout and the
> tool chain.

## Project overview

papaia Data is the analytics module of the Fidonis AI Platform. The target
picture of the draft specification ("Modul Analyse und Vorhersage") covers
datasets, charts and dashboards, a harness for generated modelling code, a
sandbox, a model registry and a prediction service. The first release is
narrower (ADR 0019, requirements DAT-01 to DAT-40): a guided key figure layer
over the platform's catalogue sources, computed in the source with the
identity of the person, with provenance on every number and a versioned
handover to Studio. Prediction, the sandbox and dashboards inside the module
are deferred. `papaia` appears only in technical identifiers; in prose the
platform is the "Fidonis AI Plattform".

The repository is building its first release. Spike code from M0 is
throw-away, not delivered, and is never copied into the product without a
review as for new code.

## Hard constraints

Non-negotiable. A change that violates one of them is rejected.

### Secrets

1. Never commit `.env` files, keys or other secrets. This repository has only
   `.env.example` with placeholders.

### Data

2. **Synthetic data only**, produced by a generator with a fixed seed in this
   repository. No real persons or companies, no competition data, no data sets
   downloaded from the network. Demo stocks of other repositories may be read
   but not copied while their origin is not settled per file.

### Clean room

3. **No access to the source material of other analytics, dashboard,
   automated-modelling or data-science assistant products**: no source code,
   package, template, prompt text, screen layout or example project — neither
   over the network nor locally. Nothing is copied or reproduced.
4. Dependencies are used through their public interface; their source is never
   copied into this repository.
5. Methods from scientific publications may be implemented anew from the
   description; prompt texts printed there are neither copied nor paraphrased.
6. **Other such products are not named** in this repository — not in code,
   documentation, commit messages, paths or package names. No claims of
   compatibility or replacement. `make lint` runs
   `scripts/check_foreign_marks.py`.
7. Own terminology only, see [docs/glossary.md](glossary.md).
8. Any tool that reads or writes code for this repository is configured so that
   it cannot fetch the material in rule 3.

### Dependencies

9. Only per [`license-allowlist.toml`](../license-allowlist.toml). Every new
   dependency is checked at its source and listed with version, license and
   source in [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md). License traps
   never enter an artefact. The sandbox package set is a lock file with
   hashes; the runner image contains no package installer.

### Attack tests

10. The cases of the attack collection test only this module's own sandbox and
    services in the local test environment. They live under `tests/`, run only
    there and never target other systems or networks.

### Commits

11. Conventional Commits, English, small, with sign-off (`git commit -s`,
    DCO 1.1); see [CONTRIBUTING.md](../CONTRIBUTING.md).

### Language and naming

12. Source code, identifiers, commits and README in English. UI and error
    texts in German and English through catalogues. Specification, ADRs and
    reports in German.

### Security

13. The guarantee set holds completely in every stage; only breadth is staged.
    Security requirements are never weakened for speed.

## Layout

```
apps/              service and user interface of the first release
deploy/compose/    dev: local PostgreSQL + Keycloak with synthetic users
deploy/images/     image of the service
spikes/sNN-*/      M0 experiments, one directory per spike, own README; not delivered
tests/             cross-package tests, trap and attack collections
docs/adr/          architecture decision records (template: 0000)
docs/m0/           measurement records of the M0 spikes with raw data
docs/upstream/     change proposals of M0 for other modules (not pursued)
docs/cra/          technical file (Cyber Resilience Act)
scripts/           repository checks (make lint)
```

## Tool chain

| Language | Tool | Requirement |
|---|---|---|
| Python | ruff, mypy (strict), pytest | `make lint test` green |
| Shell | shellcheck | `--severity=style` |
| YAML | yamllint | `--strict` with `.yamllint` |
| Dockerfiles | hadolint | CI |

Shell scripts start with `set -euo pipefail`, prefer `[[`, quote variables.
Comments explain *why*, not *what*. LF line endings, no trailing whitespace.

## Branches and commits

`feat/`, `fix/`, `docs/`, `chore/`, `ci/`, `refactor/`, `test/` prefixes;
squash-merge; subject lowercase, imperative, no trailing period.

## Further reading

- [README.md](../README.md), [CONTRIBUTING.md](../CONTRIBUTING.md), [SECURITY.md](../SECURITY.md)
- [docs/adr/](adr/), [docs/glossary.md](glossary.md)
- [docs/spec/anforderungen.md](spec/anforderungen.md) (requirement register),
  [docs/spec/STATUS.md](spec/STATUS.md)
