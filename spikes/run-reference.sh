#!/usr/bin/env bash
# Runs the host-bound spikes S1, S11 and S13 on one reference host and writes
# every raw result under docs/m0/raw/ with the host tag in the file name.
#
# Precondition: gVisor registered as runtime "runsc"
# (spikes/s01-isolation/install-gvisor.sh, run by the operator as root).
# This script itself needs no root, only access to the Docker Engine.
#
# Usage: spikes/run-reference.sh <host-tag> [s13-minutes]
#   host-tag     e.g. baremetal, proxmox, vmware, hyperv (lowercase, no spaces)
#   s13-minutes  duration of the S13 load run, default 1440 (24 h, NF-04)
set -euo pipefail

tag="${1:?usage: run-reference.sh <host-tag> [s13-minutes]}"
minutes="${2:-1440}"
[[ "$tag" =~ ^[a-z0-9-]+$ ]] || { echo "host tag: lowercase letters, digits, dashes" >&2; exit 1; }

root="$(cd "$(dirname "$0")/.." && pwd)"
raw="$root/docs/m0/raw"
cd "$root"

docker info --format '{{json .Runtimes}}' | grep -q '"runsc"' \
  || { echo "runtime runsc missing: run spikes/s01-isolation/install-gvisor.sh first" >&2; exit 1; }

step() { printf '\n== %s (%s)\n' "$1" "$(date -u +%FT%TZ)" >&2; }

step "host fingerprint"
python3 - "$tag" > "$raw/ref-host-$tag.json" <<'PY'
import json, os, platform, subprocess, sys

def sh(*cmd: str) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return (r.stdout or r.stderr).strip()

virt = sh("systemd-detect-virt") if os.path.exists("/usr/bin/systemd-detect-virt") else "unknown"
cpuinfo = open("/proc/cpuinfo").read() if os.path.exists("/proc/cpuinfo") else ""
model = next((line.split(":", 1)[1].strip() for line in cpuinfo.splitlines() if line.startswith("model name")), "")
print(json.dumps({
    "tag": sys.argv[1],
    "kernel": platform.release(),
    "machine": platform.machine(),
    "virtualisation": virt,
    "cpu_model": model,
    "cpus": os.cpu_count(),
    "kvm_device": os.path.exists("/dev/kvm"),
    "docker": sh("docker", "version", "--format", "{{.Server.Version}}"),
    "runsc": sh("runsc", "--version").splitlines()[:1],
}, indent=2))
PY

step "build runner images"
docker build -q --target runner -t papaia-data-runner:m0 spikes/s01-isolation/runner >/dev/null
docker build -q --target selftest -t papaia-data-runner-selftest:m0 spikes/s01-isolation/runner >/dev/null

step "S1 TS-01..TS-03"
python3 tests/attack/run_ts.py --runtime runsc > "$raw/s01-ts-$tag.json"
step "S1 NF-01"
python3 spikes/s01-isolation/nf01_start.py --runtime runsc > "$raw/s01-nf01-$tag.json"
step "S1 NF-02"
python3 spikes/s01-isolation/nf02_overhead.py --sandbox runsc --plain runc > "$raw/s01-nf02-$tag.json"
step "S1 library test suites"
spikes/s01-isolation/libtests.sh runsc > "$raw/s01-libtests-$tag.jsonl"

step "S11 launcher"
spikes/s11-launcher/run.sh runsc 1000 > "$raw/s11-$tag.json"

step "S13 host load (${minutes} min)"
python3 spikes/s13-host/run.py --runtime runsc --minutes "$minutes" > "$raw/s13-$tag.json"

step "done"
printf '%s\n' "$raw"/*-"$tag".* >&2
