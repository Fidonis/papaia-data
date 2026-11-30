#!/usr/bin/env bash
# Installs the pinned tools of the CI pipeline into "$CI_TOOLS/bin".
#
# The job container (pinned by digest in .github/workflows/ci.yml) brings
# Python, git and make; this script adds uv, shellcheck, hadolint, gitleaks,
# osv-scanner and Node.js (design check) as release binaries. Every download is checked against the
# SHA-256 pinned below before it is unpacked; a mismatch stops the job. Change
# a version only together with both checksums (taken from the release page of
# the tool).
#
# Usage: CI_TOOLS=/tmp/ci-tools scripts/ci/install-tools.sh TOOL...
#        (TOOL: uv, shellcheck, hadolint, gitleaks, osv-scanner, node; each job
#        installs only what its make targets need)
set -euo pipefail

UV_VERSION="0.11.28"
UV_SHA256_X86_64="e490a6464492183c5d4534a5527fb4440f7f2bb2f228162ad7e4afe076dc0224"
UV_SHA256_AARCH64="03e9fe0a81b0718d0bc84625de3885df6cc3f89a8b6af6121d6b9f6113fb6533"

SHELLCHECK_VERSION="0.11.0"
SHELLCHECK_SHA256_X86_64="b7af85e41cc99489dcc21d66c6d5f3685138f06d34651e6d34b42ec6d54fe6f6"
SHELLCHECK_SHA256_AARCH64="68a8133197a50beb8803f8d42f9908d1af1c5540d4bb05fdfca8c1fa47decefc"

HADOLINT_VERSION="2.15.1"
HADOLINT_SHA256_X86_64="c7187db94eeeeca956519a6af171adc31453941a1e777961f6e680f697c8c507"
HADOLINT_SHA256_AARCH64="f6198ef8090f404dbb771abfee086eb8c48ac177f30da7fd3510aca35b344b5d"

GITLEAKS_VERSION="8.30.1"
GITLEAKS_SHA256_X86_64="551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb"
GITLEAKS_SHA256_AARCH64="e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080"

OSV_SCANNER_VERSION="2.7.0"
OSV_SCANNER_SHA256_X86_64="160c6253e2922e9e0a6a9771c5c4c40a4b3c6090b34a3cdd5e80c96cc2e4218b"
OSV_SCANNER_SHA256_AARCH64="4061ef4c021ed3c47f203b818f337e351336cc5cd67c0274fc36bd1dfc728dd7"

# Runs the kit's browser tools of the design check (Node 22 strips the types of
# the kit's TypeScript sources); checksums from the release's SHASUMS256.txt.
NODE_VERSION="22.23.4"
NODE_SHA256_X86_64="1805bcd35e6815559bd2eb97db438d3fdb0eb3a5e6a977b7c1badca76337e9ce"
NODE_SHA256_AARCH64="6287aa46b6c375d816e63ae66d024fbbfd70404825aabdfdf898a970871d2f4b"

fail() { echo "install-tools: $*" >&2; exit 1; }

[[ $# -gt 0 ]] || fail "name at least one tool"

[[ -n "${CI_TOOLS:-}" ]] || fail "CI_TOOLS must name the tool directory"
[[ "$CI_TOOLS" == /* ]] || fail "CI_TOOLS must be an absolute path"
[[ "$(uname -s)" == Linux ]] || fail "runs in the Linux job container only"
case "$(uname -m)" in
  x86_64 | amd64) arch=X86_64 uv_arch=x86_64 sc_arch=x86_64 hl_arch=x86_64 gl_arch=x64 osv_arch=amd64 node_arch=x64 ;;
  aarch64 | arm64) arch=AARCH64 uv_arch=aarch64 sc_arch=aarch64 hl_arch=arm64 gl_arch=arm64 osv_arch=arm64 node_arch=arm64 ;;
  *) fail "unsupported machine $(uname -m)" ;;
esac

bin="$CI_TOOLS/bin"
mkdir -p "$bin"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# fetch <name> <url> <sha256>: download to $work/<name> and verify the checksum.
fetch() {
  curl -fsSL --proto '=https' --tlsv1.2 --retry 3 -o "$work/$1" "$2"
  printf '%s  %s\n' "$3" "$work/$1" | sha256sum -c --quiet - || fail "checksum mismatch for $2"
}

# pick <x86_64 value> <aarch64 value>: the value for this machine.
pick() { if [[ "$arch" == X86_64 ]]; then printf '%s' "$1"; else printf '%s' "$2"; fi; }

gh="https://github.com"

# One function per tool; each prints the installed version into the job log,
# next to the image digest of the job.
install_uv() {
  fetch uv.tgz "$gh/astral-sh/uv/releases/download/$UV_VERSION/uv-$uv_arch-unknown-linux-gnu.tar.gz" "$(pick "$UV_SHA256_X86_64" "$UV_SHA256_AARCH64")"
  tar -xzf "$work/uv.tgz" -C "$work"
  install -m 0755 "$work/uv-$uv_arch-unknown-linux-gnu/uv" "$bin/uv"
  "$bin/uv" --version
}

install_shellcheck() {
  fetch shellcheck.tgz "$gh/koalaman/shellcheck/releases/download/v$SHELLCHECK_VERSION/shellcheck-v$SHELLCHECK_VERSION.linux.$sc_arch.tar.gz" "$(pick "$SHELLCHECK_SHA256_X86_64" "$SHELLCHECK_SHA256_AARCH64")"
  tar -xzf "$work/shellcheck.tgz" -C "$work"
  install -m 0755 "$work/shellcheck-v$SHELLCHECK_VERSION/shellcheck" "$bin/shellcheck"
  "$bin/shellcheck" --version | sed -n 's/^version: /shellcheck /p'
}

install_hadolint() {
  fetch hadolint "$gh/hadolint/hadolint/releases/download/v$HADOLINT_VERSION/hadolint-linux-$hl_arch" "$(pick "$HADOLINT_SHA256_X86_64" "$HADOLINT_SHA256_AARCH64")"
  install -m 0755 "$work/hadolint" "$bin/hadolint"
  "$bin/hadolint" --version
}

install_gitleaks() {
  fetch gitleaks.tgz "$gh/gitleaks/gitleaks/releases/download/v$GITLEAKS_VERSION/gitleaks_${GITLEAKS_VERSION}_linux_$gl_arch.tar.gz" "$(pick "$GITLEAKS_SHA256_X86_64" "$GITLEAKS_SHA256_AARCH64")"
  tar -xzf "$work/gitleaks.tgz" -C "$work" gitleaks
  install -m 0755 "$work/gitleaks" "$bin/gitleaks"
  printf 'gitleaks %s\n' "$("$bin/gitleaks" version)"
}

install_osv_scanner() {
  fetch osv-scanner "$gh/google/osv-scanner/releases/download/v$OSV_SCANNER_VERSION/osv-scanner_linux_$osv_arch" "$(pick "$OSV_SCANNER_SHA256_X86_64" "$OSV_SCANNER_SHA256_AARCH64")"
  install -m 0755 "$work/osv-scanner" "$bin/osv-scanner"
  # sed reads the whole output; head would exit early and the writer would
  # die of SIGPIPE (exit 141 under pipefail).
  "$bin/osv-scanner" --version | sed -n 1p
}

# Node keeps its tree in $CI_TOOLS/node; node itself and a wrapper for npm go to
# $bin (npm finds its modules relative to its own file, not to a link).
install_node() {
  local name="node-v$NODE_VERSION-linux-$node_arch"
  fetch node.txz "https://nodejs.org/dist/v$NODE_VERSION/$name.tar.xz" "$(pick "$NODE_SHA256_X86_64" "$NODE_SHA256_AARCH64")"
  rm -rf "$CI_TOOLS/node"
  mkdir -p "$CI_TOOLS/node"
  tar -xJf "$work/node.txz" -C "$CI_TOOLS/node" --strip-components 1
  ln -sf "$CI_TOOLS/node/bin/node" "$bin/node"
  printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$CI_TOOLS/node/bin/node" "$CI_TOOLS/node/lib/node_modules/npm/bin/npm-cli.js" >"$bin/npm"
  chmod 0755 "$bin/npm"
  printf 'node %s, npm %s\n' "$("$bin/node" --version)" "$("$bin/npm" --version)"
}

for tool in "$@"; do
  case "$tool" in
    uv) install_uv ;;
    shellcheck) install_shellcheck ;;
    hadolint) install_hadolint ;;
    gitleaks) install_gitleaks ;;
    osv-scanner) install_osv_scanner ;;
    node) install_node ;;
    *) fail "unknown tool $tool" ;;
  esac
done
