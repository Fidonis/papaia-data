# papaia Data developer entry points. CI calls the same targets, so a green
# `make ci` locally means a green pipeline. One command per task.

SHELL := bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-builtin-rules

# The CI job installs its pinned tools into $(CI_TOOLS)/bin
# (scripts/ci/install-tools.sh); they come first on the PATH there.
ifneq ($(strip $(CI_TOOLS)),)
export PATH := $(CI_TOOLS)/bin:$(PATH)
endif

# `--locked` fails when uv.lock is out of date instead of silently rewriting it.
UV_RUN ?= uv run --locked
KIT := $(UV_RUN) papaia-kit

# Code read by the conformance static checks of the kit. Tests and spikes are
# not shipped and are skipped; product code joins as it appears.
STATIC_PATHS := $(wildcard scripts deploy packages apps)

DEV_DIR := deploy/compose/dev
DEV_COMPOSE := docker compose -f $(DEV_DIR)/docker-compose.yml --env-file $(DEV_DIR)/.env

HADOLINT_IMAGE ?= docker.io/hadolint/hadolint:v2.15.1@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d
# Release tools, run as containers pinned by digest (docs/images.md).
TRIVY_IMAGE ?= ghcr.io/aquasecurity/trivy:0.69.1@sha256:1c78ed1ef824ab8bb05b04359d186e4c1229d0b3e67005faacb54a7d71974f73
COSIGN_IMAGE ?= ghcr.io/sigstore/cosign/cosign:v2.4.1@sha256:b03690aa52bfe94054187142fba24dc54137650682810633901767d8a3e15b31
# Throwaway registry of the release round trip (make test-images).
REGISTRY_IMAGE ?= docker.io/library/registry:2.8.3@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373
# BuildKit of the image builds. The workflow "Images" creates its builders with
# the same one (BUILDKIT_IMAGE in .github/workflows/images.yml); another BuildKit
# version writes another image history, so a digest to pin is built with this
# one: `make release-builder`, then BUILDX_BUILDER=$(RELEASE_BUILDER) for
# `make image-build` (docs/images.md).
BUILDKIT_IMAGE := docker.io/moby/buildkit:v0.27.1@sha256:1e110c71d389d6d24f67b9438e2f7b8da749a6ff407b22a1631e025c95599368
RELEASE_BUILDER ?= papaia-data-release

.PHONY: help
help: ## List available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

.PHONY: bootstrap
bootstrap: ## Install the Python tool chain
	uv sync --locked

# ---------------------------------------------------------------------------
# Lint
# ---------------------------------------------------------------------------
.PHONY: lint
lint: check-foreign-marks check-root-markdown check-doc-links check-licenses check-images check-glossary lint-py lint-yaml lint-shell lint-docker ## Run every check, linter and type checker

.PHONY: check-foreign-marks
check-foreign-marks: ## Foreign notices and names of other products (OS-11, OS-12, OS-22)
	$(UV_RUN) python scripts/check_foreign_marks.py

.PHONY: check-root-markdown
check-root-markdown: ## Only the allowed Markdown files in the repository root (PLT-55)
	$(UV_RUN) python scripts/check_root_markdown.py

.PHONY: check-doc-links
check-doc-links: ## Relative links in Markdown files resolve to versioned files (DAT-34)
	$(UV_RUN) python scripts/check_doc_links.py

.PHONY: check-licenses
check-licenses: ## License allowlist for every locked Python environment (OS-03 to OS-06)
	$(UV_RUN) python scripts/check_licenses.py --project . --ignore papaia-data-repo
	@for lock in $$(git ls-files -co --exclude-standard -- 'spikes/*/uv.lock'); do \
		dir="$$(dirname "$$lock")"; name="$$(basename "$$dir")"; echo "check-licenses $$dir"; \
		(if [[ -n "$${UV_PROJECT_ENVIRONMENT:-}" ]]; then export UV_PROJECT_ENVIRONMENT="$$UV_PROJECT_ENVIRONMENT-spike-$$name"; fi; \
		cd "$$dir" && uv sync --locked --quiet && uv run --locked python "$(CURDIR)/scripts/check_licenses.py" \
			--project . --allowlist "$(CURDIR)/license-allowlist.toml" --ignore "spike-$$name") || exit 1; \
	done

.PHONY: check-images
check-images: ## The add-on pins every image by version and digest, hardened, not root (DAT-30, PLT-36)
	$(UV_RUN) python scripts/release_images.py check

# Texts of the interface and their glossary map live in the package, so the
# image carries the files the pages render from.
UI_I18N := apps/data/src/papaia_data/ui/i18n

.PHONY: check-glossary
check-glossary: ## Word check of the interface texts against the kit glossary, W1 to W5 (DAT-28-A3, PLT-27)
	$(KIT) words check --export-dir $(UI_I18N)/export --map $(UI_I18N)/glossary-map.yaml --exclude 'spikes/**'

# On a pull request CI checks out GitHub's merge of the head into the base. That
# commit never becomes part of the history, so the check reads the head (HEAD^2).
HISTORY_REV ?= $(shell if [ "$${GITHUB_EVENT_NAME:-}" = pull_request ] && git rev-parse -q --verify 'HEAD^2' >/dev/null; then echo 'HEAD^2'; else echo HEAD; fi)

.PHONY: check-history
check-history: ## Author, committer, sign-off, co-author lines and wording of every commit (DAT-34)
	$(KIT) repo commits $(HISTORY_REV)

.PHONY: check-static
check-static: ## Conformance static checks of the kit (exceptions in static-exceptions.toml)
	$(KIT) conformance static $(STATIC_PATHS)

.PHONY: check-handover
check-handover: ## Digest of the handover schema against its pin (kit suite handover, DAT-17-A3)
	$(KIT) conformance handover schemas/data-handover-1.json --pin-file schemas/data-handover-1.sha256

# The driver runs every case of the kit corpus through Data's handling of
# foreign content (apps/data/tests/injection_driver.py); the corpus is pinned.
INJECTION_PIN := tests/injection/kit-corpus.sha256

.PHONY: check-injection
check-injection: ## Shared corpus of injected instructions against Data, pinned corpus (PLT-60)
	$(KIT) conformance injection --driver "$(UV_RUN) python apps/data/tests/injection_driver.py" \
		--pin "$$(cat $(INJECTION_PIN))"

.PHONY: check-licenses-policy
check-licenses-policy: ## Shared license policy (PLT-40), plus the seeded-violation self test
	$(KIT) licenses check --python-project .
	@status=0; $(KIT) licenses check --records tests/fixtures/licenses/seeded-gpl.json >/dev/null 2>&1 || status=$$?; \
	if [[ $$status -ne 1 ]]; then \
		echo "check-licenses-policy: seeded forbidden license not rejected (exit $$status)" >&2; exit 1; \
	fi; echo "check-licenses-policy: seeded forbidden license rejected as expected"

.PHONY: secrets
secrets: ## Secret scan over the full git history (needs gitleaks)
	gitleaks git --redact --verbose --exit-code 1 .

.PHONY: vulns
vulns: ## Known vulnerabilities of the locked dependencies (needs osv-scanner)
	osv-scanner scan source --lockfile uv.lock

# Design check of the console (PLT-83, interface spec 3.8): pk-conform --design of
# the vendored kit over the pages of ui/pages.yaml, both themes, decided by
# scripts/check_design.py with ui/design-known.yaml. Needs Node 22 and npm; the
# tools land in .pk/ (scripts/design-tools.sh), the console runs with the test
# doubles on 127.0.0.1:$(DESIGN_PORT).
DESIGN_PORT ?= 57920
DESIGN_REPORT ?= design-report.json

.PHONY: design-tools
design-tools: ## Install pk-conform of the vendored kit, its locked peers and Chromium into .pk/
	scripts/design-tools.sh

.PHONY: design
design: design-tools ## Design check of the pages of ui/pages.yaml in both themes (DESIGN_PORT=, DESIGN_REPORT=)
	scripts/design-check.sh "$(DESIGN_PORT)" "$(DESIGN_REPORT)"

.PHONY: check-commits
check-commits: ## DCO, rights register and Conventional Commits subjects for RANGE (OS-02, PLT-38)
	@test -n "$(RANGE)" || { echo "usage: make check-commits RANGE=<base>..HEAD"; exit 2; }
	$(UV_RUN) python scripts/check_commits.py "$(RANGE)"

.PHONY: lint-py
lint-py: ## ruff (lint + format check) and mypy --strict
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .
	$(UV_RUN) mypy scripts apps/data/src

.PHONY: lint-yaml
lint-yaml: ## yamllint with the repository config
	$(UV_RUN) yamllint --strict .

.PHONY: lint-shell
lint-shell: ## shellcheck all shell scripts
	@files="$$(git ls-files -co --exclude-standard -- '*.sh')"; \
	if [[ -n "$$files" ]]; then echo "$$files" | xargs shellcheck --severity=style; else echo "no shell scripts"; fi

.PHONY: lint-docker
lint-docker: ## hadolint all Dockerfiles (local binary, else the hadolint container)
	@files="$$(git ls-files -co --exclude-standard -- '*Dockerfile*' '*Containerfile')"; \
	if [[ -z "$$files" ]]; then echo "no Dockerfiles"; \
	elif command -v hadolint >/dev/null 2>&1; then echo "$$files" | xargs hadolint; \
	elif command -v docker >/dev/null 2>&1; then \
		for df in $$files; do echo "hadolint $$df"; docker run --rm -i $(HADOLINT_IMAGE) < "$$df" || exit 1; done; \
	else echo "neither hadolint nor docker available; skipping (CI runs it)"; fi

# ---------------------------------------------------------------------------
# Test
# ---------------------------------------------------------------------------
.PHONY: test
test: ## Unit tests of the service, the repository checks, the add-on package and the dev environment
	$(UV_RUN) pytest scripts/tests tests/repo tests/contract tests/addon tests/guard apps/data/tests -m "not core and not live and not registry and not db" \
		--cov=scripts --cov=papaia_data --cov-report=term-missing --cov-fail-under=80

# Throwaway PostgreSQL of `make test-db`: the image pinned for the add-on's
# data-db, bound to 127.0.0.1 only, data in a tmpfs, removed afterwards. With
# DATA_TEST_DATABASE_URL set, that server is used and nothing is started. The
# tests drop and recreate the schema `data` of that database.
TEST_DB_NAME ?= papaia-data-test-db
TEST_DB_PORT ?= 56533
TEST_DB_DOCKER_OPTS ?=

.PHONY: test-db
test-db: ## Store and migration tests against a throwaway PostgreSQL (Docker; removed afterwards)
	@if [[ -n "$${DATA_TEST_DATABASE_URL:-}" ]]; then \
		exec $(UV_RUN) pytest apps/data/tests -m db -p no:cacheprovider; \
	fi; \
	image="$$($(IMAGES) refs --foreign | grep '/postgres:')"; \
	test -n "$$image" || { echo "test-db: no pinned PostgreSQL image in the add-on" >&2; exit 1; }; \
	password="$$(openssl rand -hex 24)"; \
	trap 'docker stop $(TEST_DB_NAME) >/dev/null 2>&1 || true' EXIT; \
	docker run -d --rm --name $(TEST_DB_NAME) $(TEST_DB_DOCKER_OPTS) \
		-p 127.0.0.1:$(TEST_DB_PORT):5432 --tmpfs /var/lib/postgresql/data \
		-e POSTGRES_DB=data -e POSTGRES_USER=data -e POSTGRES_PASSWORD="$$password" "$$image" >/dev/null; \
	for _ in $$(seq 60); do \
		docker exec $(TEST_DB_NAME) pg_isready -q -h 127.0.0.1 -U data -d data && break; sleep 1; \
	done; \
	DATA_TEST_DATABASE_URL="postgresql://data:$$password@127.0.0.1:$(TEST_DB_PORT)/data" \
		$(UV_RUN) pytest apps/data/tests -m db -p no:cacheprovider

.PHONY: test-core
test-core: ## Install and uninstall the add-on with a core checkout (PAPAIA_CORE=<path>)
	@test -n "$(PAPAIA_CORE)" || { echo "usage: make test-core PAPAIA_CORE=<core checkout>"; exit 2; }
	PAPAIA_CORE="$(abspath $(PAPAIA_CORE))" $(UV_RUN) pytest tests/stack -m core -p no:cacheprovider

.PHONY: test-live
test-live: ## Build the image and run the add-on's compose file (Docker; removed afterwards)
	$(UV_RUN) pytest tests/stack -m live -p no:cacheprovider

.PHONY: test-images
test-images: ## Release round trip on a throwaway registry: build, list, push, sign, verify (Docker, buildx)
	$(UV_RUN) pytest -m registry tests/stack/test_image_release_live.py -p no:cacheprovider

# ---------------------------------------------------------------------------
# Release images (DAT-30, PLT-36, PLT-37; docs/images.md)
# ---------------------------------------------------------------------------
IMAGE_OUT ?= dist/images
IMAGES := $(UV_RUN) python scripts/release_images.py
DOCKER_RUN_OPTS ?=
# The scanner and the signing tool run as containers pinned by digest, without
# capabilities and as the calling user, who owns the cache, the output and the
# registry sign-in. The scanner reads the archive and the checkout read-only.
TRIVY_CACHE ?= $(HOME)/.cache/papaia-data-trivy
TRIVY := docker run --rm $(DOCKER_RUN_OPTS) --user "$$(id -u):$$(id -g)" --cap-drop ALL \
	--security-opt no-new-privileges:true -e HOME=/tmp -v "$(TRIVY_CACHE):/cache" -v "$(CURDIR):/work:ro" -w /work \
	-v "$(abspath $(IMAGE_OUT)):/out" $(TRIVY_IMAGE) --cache-dir /cache
# The scanner writes its complete report (every severity, fixed and not fixed);
# scripts/scan_gate.py decides with security/exceptions.yaml (docs/images.md).
TRIVY_REPORT := --format json --scanners vuln --no-progress --timeout 20m
SCAN_OUT := $(IMAGE_OUT)/scan
GATE := $(UV_RUN) python scripts/scan_gate.py
COSIGN_RUN := docker run --rm $(DOCKER_RUN_OPTS) --user "$$(id -u):$$(id -g)" --cap-drop ALL \
	--security-opt no-new-privileges:true -e HOME=/tmp
# The key and its passphrase are read from the environment (COSIGN_PRIVATE_KEY,
# COSIGN_PASSWORD) and passed on by name only, to the signing calls only; they
# never appear in a command.
COSIGN_KEY := -e COSIGN_PRIVATE_KEY -e COSIGN_PASSWORD
# The registry sign-in of the calling user, read-only, when there is one.
COSIGN_AUTH := cfg="$${DOCKER_CONFIG:-$$HOME/.docker}/config.json"; auth=(); \
	if [[ -f "$$cfg" ]]; then auth=(-v "$$cfg:/tmp/docker/config.json:ro" -e DOCKER_CONFIG=/tmp/docker); fi
# Signatures and attestations are stored in the registry next to the image, not
# in the public transparency log: an entry there would publish the digest and the
# path of a private registry. `COSIGN_FLAGS=` (empty) writes the log entries, for
# a public release; verification then runs with `COSIGN_VERIFY_FLAGS=`.
COSIGN_FLAGS ?= --tlog-upload=false
COSIGN_VERIFY_FLAGS ?= --insecure-ignore-tlog=true

# A builder of the same name that runs another BuildKit is refused, not reused.
.PHONY: release-builder
release-builder: ## Builder with the BuildKit of the workflow "Images", for a digest to pin (then BUILDX_BUILDER=$(RELEASE_BUILDER))
	@if docker buildx inspect $(RELEASE_BUILDER) >/dev/null 2>&1; then \
		docker buildx inspect $(RELEASE_BUILDER) | grep -Fq 'image="$(BUILDKIT_IMAGE)"' \
			|| { echo "release-builder: $(RELEASE_BUILDER) does not run $(BUILDKIT_IMAGE); remove it (docker buildx rm $(RELEASE_BUILDER))" >&2; exit 1; }; \
	else \
		docker buildx create --name $(RELEASE_BUILDER) --driver docker-container \
			--driver-opt image=$(BUILDKIT_IMAGE) --platform linux/amd64,linux/arm64 >/dev/null; \
	fi
	docker buildx inspect --bootstrap $(RELEASE_BUILDER) | grep -E '^(Driver|BuildKit version):'

.PHONY: image-build
image-build: ## Build the image for amd64 and arm64 into $(IMAGE_OUT) (OCI archive and one layout per platform, no push)
	$(IMAGES) build --out $(IMAGE_OUT) $(IMAGE_BUILD_FLAGS)

# The release digest is the one of the CI build (step summary of the workflow
# "Images"): `make image-pin IMAGE_DIGEST=sha256:...` writes that one instead of
# the digest of the last local build (docs/images.md).
.PHONY: image-pin
image-pin: ## Write the digest of the last image-build (or IMAGE_DIGEST) into the add-on (compose file and .env.example)
	$(IMAGES) pin --out $(IMAGE_OUT) $(if $(IMAGE_DIGEST),--digest '$(IMAGE_DIGEST)')
	$(IMAGES) check

.PHONY: image-verify-pin
image-verify-pin: ## The add-on pins the digest of the last image-build (or IMAGE_DIGEST), in every file
	$(IMAGES) verify-pin --out $(IMAGE_OUT) $(if $(IMAGE_DIGEST),--digest '$(IMAGE_DIGEST)')

.PHONY: image-summary
image-summary: ## Markdown of the last image-build: built reference, pin, manifest per platform (CI step summary)
	@$(IMAGES) summary --out $(IMAGE_OUT)

.PHONY: image-sbom
image-sbom: ## CycloneDX list of the built image per platform into $(IMAGE_OUT)
	@mkdir -p "$(TRIVY_CACHE)" $(IMAGE_OUT)
	@for arch in amd64 arm64; do \
		$(TRIVY) image --input "/out/papaia-data.$$arch" --format cyclonedx \
			--no-progress --output "/out/papaia-data.$$arch.cdx.json" || exit 1; \
		echo "image-sbom: $(IMAGE_OUT)/papaia-data.$$arch.cdx.json"; \
	done

.PHONY: image-packages
image-packages: ## Fixed Debian packages (floors in deploy/images/images.toml) in the lists of image-sbom, amd64 and arm64
	$(IMAGES) packages --out $(IMAGE_OUT)

.PHONY: image-scan
# The list of pinned images comes from the add-on (release_images.py refs
# --foreign); a failing or an empty list fails the target instead of scanning nothing.
# Reports, no-fix.txt and summary.md land in $(SCAN_OUT) (CI artifact image-scan-reports).
image-scan: ## Scan the built image and every pinned image (amd64, arm64); fixable "high" and "critical" fail
	@mkdir -p "$(TRIVY_CACHE)" "$(SCAN_OUT)"
	@own="$$($(IMAGES) built --out $(IMAGE_OUT))" || exit 1; \
	refs="$$($(IMAGES) refs --foreign)" || exit 1; \
	test -n "$$refs" || { echo "image-scan: no pinned image to scan" >&2; exit 1; }; \
	scans=(); \
	for arch in amd64 arm64; do \
		echo "image-scan: $$own linux/$$arch"; \
		report="papaia-data.linux-$$arch.json"; \
		$(TRIVY) image --input "/out/papaia-data.$$arch" $(TRIVY_REPORT) --output "/out/scan/$$report" || exit 1; \
		scans+=(--scan own "$$own" "linux/$$arch" "$(SCAN_OUT)/$$report"); \
	done; \
	for ref in $$refs; do \
		name="$${ref%%@*}"; name="$${name##*/}"; name="$${name//:/-}"; \
		for arch in amd64 arm64; do \
			echo "image-scan: $$ref linux/$$arch"; \
			report="$$name.linux-$$arch.json"; \
			$(TRIVY) image --platform "linux/$$arch" "$$ref" $(TRIVY_REPORT) --output "/out/scan/$$report" || exit 1; \
			scans+=(--scan foreign "$$ref" "linux/$$arch" "$(SCAN_OUT)/$$report"); \
		done; \
	done; \
	$(GATE) --out "$(SCAN_OUT)" "$${scans[@]}"

# Seeded reports (scripts/tests/fixtures/scan): a gate that stops gating is noticed.
GATE_FIXTURES := scripts/tests/fixtures/scan
GATE_SEED := ghcr.io/fidonis/papaia-data:0.0.0@sha256:0000000000000000000000000000000000000000000000000000000000000000
GATE_SELFTEST_OUT := $(IMAGE_OUT)/gate-selftest

.PHONY: scan-gate-selftest
scan-gate-selftest: ## The gate fails seeded fixable findings and passes seeded ones without a fix
	@mkdir -p "$(GATE_SELFTEST_OUT)"
	@log="$(GATE_SELFTEST_OUT)/fixable.log"; status=0; \
	GITHUB_STEP_SUMMARY= $(GATE) --out "$(GATE_SELFTEST_OUT)/fixable" --scan own $(GATE_SEED) linux/amd64 \
		$(GATE_FIXTURES)/fixable.json > "$$log" 2>&1 || status=$$?; \
	cat "$$log"; \
	if [[ $$status -ne 1 ]]; then \
		echo "scan-gate-selftest: the gate did not fail the seeded fixable findings (exit $$status)" >&2; exit 1; \
	fi; \
	for vid in CVE-2026-990001 CVE-2026-990002; do \
		grep -q "FAIL .* $$vid " "$$log" \
			|| { echo "scan-gate-selftest: $$vid is not named as failing" >&2; exit 1; }; \
	done; \
	GITHUB_STEP_SUMMARY= $(GATE) --out "$(GATE_SELFTEST_OUT)/no-fix" --scan own $(GATE_SEED) linux/amd64 \
		$(GATE_FIXTURES)/no-fix.json \
		|| { echo "scan-gate-selftest: the gate failed the seeded findings without a fix" >&2; exit 1; }; \
	test "$$(wc -l < "$(GATE_SELFTEST_OUT)/no-fix/no-fix.txt")" -eq 2 \
		|| { echo "scan-gate-selftest: the seeded findings without a fix are not listed" >&2; exit 1; }; \
	echo "scan-gate-selftest: seeded fixable findings fail, seeded findings without a fix pass"

.PHONY: release-check
# No release while an entry of security/exceptions.yaml lacks the security
# officer's countersignature; the scan gate of milestone branches accepts
# pending entries (docs/images.md). The tag job runs the same check. The newest
# core release must also accept the pinned third-party images (core-list).
release-check: ## A release needs its version, every exception entry signed and images the newest core accepts
	$(IMAGES) tag "v$$($(IMAGES) version)"
	$(IMAGES) core-list

.PHONY: image-upstream
# Weekly (workflow Images): reads the registry index only, anonymously.
image-upstream: ## The tag of every excepted third-party image still points to the pinned digest
	$(IMAGES) upstream

.PHONY: image-push
# The archive build runs first and must give the pinned digest; only then a
# command names the registry (IMAGE_PUSH_PREFIX, read by the script from the
# environment). The registry build is compared with the pin once more.
image-push: release-check ## Push the pinned image to IMAGE_PUSH_PREFIX, only after the build gave the pinned digest
	$(IMAGES) push --out $(IMAGE_OUT)

.PHONY: image-sign
image-sign: ## Sign the pushed image and attach its CycloneDX lists (cosign, key from the environment)
	@test -n "$${COSIGN_PRIVATE_KEY:-}" || { echo "COSIGN_PRIVATE_KEY is not set" >&2; exit 2; }
	@ref="$$($(IMAGES) sign-ref)" || exit 1; \
	$(COSIGN_AUTH); \
	$(COSIGN_RUN) $(COSIGN_KEY) "$${auth[@]}" $(COSIGN_IMAGE) sign --yes --recursive \
		--key env://COSIGN_PRIVATE_KEY $(COSIGN_FLAGS) "$$ref" || exit 1; \
	for arch in amd64 arm64; do \
		$(COSIGN_RUN) $(COSIGN_KEY) "$${auth[@]}" -v "$(abspath $(IMAGE_OUT)):/out:ro" $(COSIGN_IMAGE) attest --yes \
			--type cyclonedx --predicate "/out/papaia-data.$$arch.cdx.json" \
			--key env://COSIGN_PRIVATE_KEY $(COSIGN_FLAGS) "$$ref" || exit 1; \
	done; \
	echo "image-sign: signed $$ref"

.PHONY: image-verify
image-verify: ## Verify signature and CycloneDX lists of the pinned image with COSIGN_PUBLIC_KEY (path)
	@test -f "$${COSIGN_PUBLIC_KEY:-}" || { echo "COSIGN_PUBLIC_KEY must name the public key file" >&2; exit 2; }
	@ref="$$($(IMAGES) sign-ref)" || exit 1; \
	$(COSIGN_AUTH); \
	key=(-v "$$COSIGN_PUBLIC_KEY:/key/cosign.pub:ro"); \
	$(COSIGN_RUN) "$${auth[@]}" "$${key[@]}" $(COSIGN_IMAGE) verify --key /key/cosign.pub \
		$(COSIGN_VERIFY_FLAGS) "$$ref" >/dev/null || exit 1; \
	$(COSIGN_RUN) "$${auth[@]}" "$${key[@]}" $(COSIGN_IMAGE) verify-attestation --type cyclonedx \
		--key /key/cosign.pub $(COSIGN_VERIFY_FLAGS) "$$ref" >/dev/null || exit 1; \
	echo "image-verify: signature and lists valid for $$ref"

# ---------------------------------------------------------------------------
# CI pipeline (.github/workflows/ci.yml)
# ---------------------------------------------------------------------------
.PHONY: ci-restore-owner
ci-restore-owner: ## Give the checkout back to the owner of its directory (last step of the root job containers; GNU stat)
	chown -R "$$(stat -c %u:%g "$(CURDIR)")" "$(CURDIR)"

.PHONY: ci
ci: lint test check-licenses-policy check-history check-static check-handover check-injection secrets vulns ## Every check of the CI pipeline
	$(MAKE) check-commits RANGE=HEAD

# ---------------------------------------------------------------------------
# Development environment
# ---------------------------------------------------------------------------
.PHONY: dev-env
dev-env: ## Write deploy/compose/dev/.env with random secrets (once) and render the realm
	$(DEV_DIR)/make-env.sh

.PHONY: dev-up
dev-up: dev-env ## Start PostgreSQL and Keycloak with synthetic users of the four roles
	$(DEV_COMPOSE) up -d --wait

.PHONY: dev-smoke
dev-smoke: ## Smoke test the running dev environment (database, realm, four roles)
	DATA_DEV_SMOKE=1 $(UV_RUN) pytest tests/repo -q -p no:cacheprovider

.PHONY: dev-down
dev-down: ## Stop the dev environment (volumes are kept)
	$(DEV_COMPOSE) down

.PHONY: dev-reset
dev-reset: ## Stop the dev environment and delete its volumes
	$(DEV_COMPOSE) down -v

# ---------------------------------------------------------------------------
# Demo data of the test stack (deploy/compose/test/README.md)
# ---------------------------------------------------------------------------
.PHONY: demo-data
demo-data: ## Generate the synthetic demo data of the test stack (fixed seed)
	$(UV_RUN) python scripts/demo_data.py generate

.PHONY: demo-data-check
demo-data-check: ## Generated demo data matches deploy/compose/test/demo-data.sha256
	$(UV_RUN) python scripts/demo_data.py check

# ---------------------------------------------------------------------------
# M0 spikes (each spike directory has its own README and project)
# ---------------------------------------------------------------------------
.PHONY: spikes-list
spikes-list: ## List the spike directories
	@ls -1d spikes/s*/ 2>/dev/null || echo "no spikes yet"
