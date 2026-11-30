# Third-party licenses

papaia Data has not shipped an artefact yet. This file lists every third-party
component the repository uses today, with the license checked at the source
(the package's own license metadata or license file). `make lint` runs
`scripts/check_licenses.py` against [`license-allowlist.toml`](license-allowlist.toml)
for every locked Python environment (OS-03). Regenerate the Python tables with
`uv run python scripts/check_licenses.py --project . --markdown`.

## Container images (development environment, not shipped)

| Image | Version | License | Source checked |
|---|---|---|---|
| `postgres` | 18.3 | PostgreSQL License (server); Debian base image with GPL system programs | image labels; pinned as in the platform core |
| `quay.io/keycloak/keycloak` | 26.7.0 | Apache-2.0 | `/opt/keycloak/LICENSE.txt` in the image; pinned as in the platform core |

## Python — repository tool chain (build and test only, never shipped)

Checked against package metadata on 2026-11-22. GPL tools that run standalone and never enter an artefact: `yamllint`. `papaia-kit` is the shared platform kit, vendored as a wheel (`kit.lock`).

| Package | Version | License (metadata) | Scope |
|---|---|---|---|
| ast_serialize | 0.13.1 | MIT | dev |
| attrs | 26.1.0 | MIT | dev |
| cffi | 2.1.1 | MIT-0 | dev |
| coverage | 7.17.3 | Apache-2.0 | dev |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | dev |
| iniconfig | 2.3.1 | MIT | dev |
| Jinja2 | 3.1.6 | BSD-3-Clause (metadata: classifier "BSD License"; verified in `license-exceptions.toml`) | dev |
| jsonschema | 4.26.0 | MIT | dev |
| jsonschema-specifications | 2025.9.1 | MIT | dev |
| librt | 0.16.0 | MIT | dev |
| MarkupSafe | 3.0.4 | BSD-3-Clause | dev |
| mypy | 2.4.1 | MIT | dev |
| mypy_extensions | 1.2.0 | MIT | dev |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | dev |
| papaia-kit | 0.1.0 | MIT | dev |
| pathspec | 1.1.1 | Mozilla Public License 2.0 (MPL 2.0) | dev |
| pluggy | 1.7.0 | MIT License | dev |
| pycparser | 3.12 | BSD-3-Clause | dev |
| Pygments | 2.21.0 | BSD-2-Clause | dev |
| PyJWT | 2.15.1 | MIT | dev |
| pytest | 9.2.0 | MIT | dev |
| pytest-cov | 7.1.0 | MIT | dev |
| PyYAML | 6.0.3 | MIT License | dev |
| referencing | 0.37.0 | MIT | dev |
| rpds-py | 2026.9.1 | MIT | dev |
| ruff | 0.17.5 | MIT | dev |
| types-PyYAML | 6.0.12.20261113 | Apache-2.0 | dev |
| typing_extensions | 4.16.0 | PSF-2.0 | dev |
| yamllint | 1.38.0 | GPL-3.0-or-later | dev |

## CI pipeline (build and test only, never shipped)

The job container and the release binaries installed by `scripts/ci/install-tools.sh` (SHA-256 pinned per architecture) run only in CI.

| Component | Version | License | Source checked |
|---|---|---|---|
| `python` container image (Debian trixie) | 3.12.13, pinned by digest | PSF-2.0 (Python); Debian base with GPL system programs | Docker official image, not part of an artefact |
| uv | 0.11.28 | Apache-2.0 OR MIT | `LICENSE-APACHE` and `LICENSE-MIT` of the project repository |
| shellcheck | 0.11.0 | GPL-3.0 | license file of the project repository; standalone tool |
| hadolint | 2.15.1 | GPL-3.0 | license file of the project repository; standalone tool |
| gitleaks | 8.30.1 | MIT | license file of the project repository |
| osv-scanner | 2.7.0 | Apache-2.0 | license file of the project repository |
| Node.js | 22.23.4 | MIT (bundled components under their own permissive licenses) | `LICENSE` of the release archive; runs the design check only |
| `@papaia/kit` npm package (`pk-conform`, `pk-audit`) | 0.1.0 | MIT | `LICENSE` and `THIRD_PARTY_LICENSES.md` in the vendored package (`vendor/papaia-kit/js/`) |
| playwright-core | 1.65.1 | Apache-2.0 | `license` of `scripts/design/package-lock.json`; design check only |
| axe-core | 4.14.1 | MPL-2.0 | `license` of `scripts/design/package-lock.json`; unmodified, design check only, never in an artefact |
| Chromium of playwright-core | build of playwright-core 1.65.1 | BSD-3-Clause and the licenses of its bundled components | downloaded by `playwright-core install chromium`; design check only |

## Images of the add-on (shipped from the first release)

`deploy/papaia-addon/docker-compose.yml` pins both images by version and digest (`docs/images.md`). The CycloneDX list of each platform image (`make image-sbom`) names every package inside the built image.

| Image | Version | License | Source checked |
|---|---|---|---|
| `docker.io/library/python` (base of `papaia-data`) | 3.12.16-slim-trixie, pinned by digest | PSF-2.0 (Python); Debian base with GPL system programs | Docker official image; same base as the platform core |
| `docker.io/library/postgres` (`data-db`) | 16.16, pinned by digest | PostgreSQL License (server); Debian base with GPL system programs | image labels; separate container, unchanged upstream image |

## Release tools (build, list, scan and sign; never shipped)

Run as containers pinned by digest (`Makefile`, `.github/workflows/images.yml`).

| Component | Version | License | Use |
|---|---|---|---|
| `aquasecurity/trivy` | 0.69.1 | Apache-2.0 | CycloneDX lists and vulnerability scan of the images |
| `sigstore/cosign` | 2.4.1 | Apache-2.0 | Signature, attestations and their verification |
| `library/registry` | 2.8.3 | Apache-2.0 | Throwaway registry of `make test-images` |
| `moby/buildkit` | 0.27.1 | Apache-2.0 | Builder of the release images in CI |

## Spikes (M0, never shipped)

Each Python spike project under `spikes/` has its own lock file and is checked by `make check-licenses`; its packages are listed in its README (`spikes/common/README.md`).

| Component | Version | License | Scope, source checked |
|---|---|---|---|
| npm packages of `spikes/s05-charts` (vega 6.4.0, vega-lite 6.5.0, vega-interpreter 2.3.2, esbuild 0.28.2 and 104 transitive) | per `package-lock.json` | MIT 45, BSD-3-Clause 34, ISC 27, Unlicense 1, 0BSD 1 | spike only; `license` field of each installed `package.json`, `node licenses.mjs` |
| Runner image `papaia-data-runner:m0` (`spikes/s01-isolation/runner/requirements.lock`, hashes) | cloudpickle 3.1.2, formulaic 1.2.2, interface-meta 2.0.1, joblib 1.6.0, ml-dtypes 0.7.0, narwhals 2.29.0, numpy 2.5.5, onnx 1.23.2, packaging 26.3, pandas 3.1.1, patsy 1.0.3, protobuf 7.36.2, pyarrow 26.0.1, python-dateutil 4.0.0, scikit-learn 1.9.1, scipy 1.18.1, skl2onnx 1.20.0, statsmodels 0.15.0, threadpoolctl 3.8.0, typing-extensions 4.16.0, tzdata 2026.6, wrapt 2.5.2 | BSD-3-Clause, MIT, Apache-2.0, BSD-2-Clause, PSF-2.0; numpy additionally 0BSD, Zlib, CC0-1.0 | runner prototype of S1, S2, S11, S13; installed package metadata read in the image (`importlib.metadata`); scipy metadata names only the copyright line, its bundled `LICENSE.txt` is BSD-3-Clause. **Bundled native libraries** (listed in the wheels' `LICENSE.txt`): OpenBLAS BSD-3-Clause, LAPACK BSD-3-Clause-Open-MPI, GCC runtime/libgfortran GPL-3.0-or-later WITH GCC-exception-3.1 (numpy, scipy), libquadmath LGPL-2.1-or-later (scipy), all unmodified shared libraries — open point for the shipped runner, ADR 0016 |
| Runner self-test image (`requirements-test.lock`) | the above plus pytest 9.2.0, pluggy 1.7.0, iniconfig 2.3.1, Pygments 2.21.0, attrs 26.1.0, sortedcontainers 2.4.0, hypothesis 6.140.0 | MIT, BSD-2-Clause, Apache-2.0; **hypothesis MPL-2.0** (exception, ADR 0016) | library test suites of S1 only, never shipped |
| `python:3.12-slim` image | 3.12 | PSF-2.0 (Python); Debian base with GPL system programs | stand-in sandbox in S7; image labels |
| `papaia-flow:dev` image | local build of the sister module | MIT | used unchanged as `flow-egress` in S14 |
| `mcr.microsoft.com/mssql/server` image | 2022-latest (CU28) | proprietary, Microsoft license terms (evaluation/developer use) | **test source in S14 only, never in an artefact**; accepted per run with `ACCEPT_EULA=Y` |
| Google Chrome | 157 | proprietary | installed browser of the maintainer, used headless in S5; not part of the repository |
