#!/usr/bin/env bash
# Installs gVisor (runsc) as an additional Docker runtime on a Linux reference
# host. Run by the operator with root rights; the module never runs it itself.
#
# The release is pinned and its archive checked against a SHA-512 recorded in
# this file, so a later upstream release cannot change what is installed. Since
# the releases of autumn 2026 the binaries ship as one archive
# (gvisor.tar.bz2), no longer as single files. The platform is "systrap",
# which needs no nested virtualisation (customer VMs on Proxmox, VMware,
# Hyper-V).
#
# Usage: sudo ./install-gvisor.sh
set -euo pipefail

release="20261102"
declare -A sha512=(
  [aarch64]="574b5775b4417618f63c8506e6bb237e370df85722832a5d0c3831382155e55e59d4cfa993a1e9bbe1b1cf04346ffd48b20aaa879c6ed9a52c680f762fd19980"
  [x86_64]="2e6671bb2d033b871c5811ab57e16ac570988b0e0054c525f911cfaf191bab3ca4efb08e0a98daa4b9e7d248f9e5776ef2ef2f8a6b82d829646a42924c98bb05"
)

arch="$(uname -m)"
[[ "$(id -u)" -eq 0 ]] || { echo "run as root (sudo)" >&2; exit 1; }
[[ "$(uname -s)" == "Linux" ]] || { echo "Linux only" >&2; exit 1; }
[[ -n "${sha512[$arch]:-}" ]] || { echo "unsupported architecture: $arch" >&2; exit 1; }
command -v docker >/dev/null || { echo "docker missing" >&2; exit 1; }

url="https://storage.googleapis.com/gvisor/releases/release/${release}/${arch}/gvisor.tar.bz2"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
curl -fsSL -o "$work/gvisor.tar.bz2" "$url"
echo "${sha512[$arch]}  $work/gvisor.tar.bz2" | sha512sum -c -
tar -xjf "$work/gvisor.tar.bz2" -C "$work"
install -m 0755 "$work/runsc" "$work/containerd-shim-runsc-v1" /usr/local/bin/
# runsc of these releases starts its sentry and helpers from gvisor-bin/ next
# to its own binary; without it every sandbox start fails.
install -d -m 0755 /usr/local/bin/gvisor-bin
install -m 0755 "$work"/gvisor-bin/* /usr/local/bin/gvisor-bin/

# Registers the runtime "runsc" in /etc/docker/daemon.json (keeps other keys).
# --oci-seccomp applies the engine's seccomp profile inside the sandbox as a
# second layer; without it gVisor ignores the profile and new user namespaces
# succeed (S1 stand-in run, probes TS-02-04 and TS-02-12).
/usr/local/bin/runsc install -- --platform=systrap --oci-seccomp
systemctl reload docker || systemctl restart docker

docker info --format '{{json .Runtimes}}' | grep -q runsc
/usr/local/bin/runsc --version
echo "gVisor ${release} registered as Docker runtime 'runsc'."
