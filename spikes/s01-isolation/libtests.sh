#!/usr/bin/env bash
# S1: test suites of the core libraries of the package set inside the sandbox.
# Runs the self-test image (runner plus pytest) with the hardening of the
# runner and the given runtime; one JSON line per suite on stdout.
# Usage: ./libtests.sh [runc|runsc] [suite prefix]
set -euo pipefail
runtime="${1:-runsc}"
# f2py and the memory-policy tests build extension modules at test time and
# need a compiler; the runner has none on purpose.
np_dir=/opt/venv/lib/python3.12/site-packages/numpy
suites=(
  "numpy --ignore=$np_dir/f2py --ignore=$np_dir/_core/tests/test_mem_policy.py"
  "scipy.linalg scipy.stats"
  "pandas.tests.frame pandas.tests.groupby"
  "sklearn.linear_model sklearn.ensemble sklearn.preprocessing sklearn.model_selection"
)
only="${2:-}"
for suite in "${suites[@]}"; do
  [[ -z "$only" || "$suite" == "$only"* ]] || continue
  start=$(date +%s)
  read -ra mods <<<"$suite"
  set +e
  out="$(docker run --rm --runtime "$runtime" --label de.fidonis.module=papaia-data-s01 \
    --network none --read-only --tmpfs /tmp:size=2g --cap-drop ALL --security-opt no-new-privileges \
    --user 65534:65534 --pids-limit 512 --memory 8g --cpus 4 -e HOME=/tmp \
    papaia-data-runner-selftest:m0 -q -p no:cacheprovider -x --pyargs "${mods[@]}" -m "not slow and not network" 2>&1)"
  rc=$?
  set -e
  out="$(tail -1 <<<"$out")"
  printf '{"runtime": "%s", "suite": "%s", "rc": %d, "seconds": %d, "summary": "%s"}\n' \
    "$runtime" "$suite" "$rc" "$(( $(date +%s) - start ))" "${out//\"/\'}"
done
