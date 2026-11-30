#!/usr/bin/env bash
# Design check of the Data console with the kit's browser tool (PLT-83, interface spec 3.8).
#
# Serves the console with the test doubles on 127.0.0.1 (apps/data/tests/design_serve.py),
# runs `pk-conform --design` of the vendored kit on the pages of ui/pages.yaml
# (scripts/check_design.py --pages; the steps of the guided dialog at the paths
# of the project the test console walks, --samples) in both themes, and lets scripts/check_design.py
# decide with ui/design-known.yaml. Known accessibility findings come from
# ui/a11y-known.yaml. pk-conform comes from .pk/ (scripts/design-tools.sh), the
# contract files it reads (--kit-dir) from the installed kit wheel (papaia_kit/_data).
#
# Usage (from the repository root): scripts/design-check.sh PORT REPORT
#   PORT     free port on 127.0.0.1 for the console
#   REPORT   where the JSON report of pk-conform is written
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: scripts/design-check.sh PORT REPORT" >&2
  exit 2
fi
port=$1
report=$2
conform=.pk/package/bin/pk-conform.ts
if [[ ! -f "${conform}" ]]; then
  echo "design-check: ${conform} is missing, run scripts/design-tools.sh first" >&2
  exit 2
fi
if ! [[ "${port}" =~ ^[0-9]{4,5}$ ]] || ((port < 1024 || port > 65535)); then
  echo "design-check: port must be between 1024 and 65535" >&2
  exit 2
fi
kit_dir=$(uv run --locked python -c 'from importlib.resources import files; print(files("papaia_kit") / "_data")')
if [[ ! -f "${kit_dir}/contract/specimen-expected.light.json" ]]; then
  echo "design-check: the installed kit carries no contract files" >&2
  exit 2
fi

# A report of an earlier run must never be read as the result of this one.
rm -f "${report}"
work=$(mktemp -d)
state="${work}/storage-state.json"
samples="${work}/samples.txt"
server=""
cleanup() {
  if [[ -n "${server}" ]]; then kill "${server}" 2>/dev/null || true; fi
  rm -rf "${work}"
}
trap cleanup EXIT

PYTHONPATH=apps/data/tests uv run --locked python apps/data/tests/design_serve.py \
  --port "${port}" --storage-state "${state}" --samples "${samples}" &
server=$!
for _ in $(seq 1 100); do
  [[ -s "${state}" ]] && break
  kill -0 "${server}" 2>/dev/null || { echo "design-check: the console did not start" >&2; exit 2; }
  sleep 0.3
done
[[ -s "${state}" ]] || { echo "design-check: no signed-in session" >&2; exit 2; }

pages=()
while IFS= read -r page; do pages+=(--page "${page}"); done < <(
  uv run --locked python scripts/check_design.py --pages ui/pages.yaml --samples "${samples}"
)

# Exit 1 of pk-conform means findings; the gate below decides on them. 2 and 3 are errors.
status=0
node "${conform}" --design \
  --base-url "http://127.0.0.1:${port}" "${pages[@]}" \
  --themes light,dark --lang de --storage-state "${state}" \
  --known ui/a11y-known.yaml --kit-dir "${kit_dir}" --report "${report}" || status=$?
if ((status > 1)); then
  echo "design-check: pk-conform failed with exit ${status}" >&2
  exit "${status}"
fi
uv run --locked python scripts/check_design.py --report "${report}" \
  --known ui/design-known.yaml --page-list ui/pages.yaml
