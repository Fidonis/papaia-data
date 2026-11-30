#!/usr/bin/env bash
# Runs inside a container that mounts a restored lake at /lake and gets the
# restored catalog on stdin (sha bytes per line). Prints one JSON object.
# cheap: the reference check of data-control (file exists, size matches).
# truth: every catalogued file rehashed; a gap is a catalog row whose file is
# missing or whose content does not match its name.
set -euo pipefail
rows=0; flagged=0; truth=0; undetected=0
while read -r sha bytes; do
  [[ -z "$sha" ]] && continue
  rows=$((rows + 1))
  f="/lake/$sha.bin"
  cheap_bad=0; true_bad=0
  if [[ ! -f "$f" ]] || [[ "$(stat -c %s "$f")" != "$bytes" ]]; then cheap_bad=1; fi
  if [[ ! -f "$f" ]] || [[ "$(sha256sum "$f" | cut -d' ' -f1)" != "$sha" ]]; then true_bad=1; fi
  flagged=$((flagged + cheap_bad)); truth=$((truth + true_bad))
  if (( true_bad && !cheap_bad )); then undetected=$((undetected + 1)); fi
done
files=$(find /lake -maxdepth 1 -name '*.bin' | wc -l)
tmp=$(find /lake/tmp -type f 2>/dev/null | wc -l)
printf '{"catalog_rows": %d, "lake_files": %d, "tmp_files": %d, "flagged": %d, "true_gaps": %d, "undetected": %d}\n' \
  "$rows" "$files" "$tmp" "$flagged" "$truth" "$undetected"
