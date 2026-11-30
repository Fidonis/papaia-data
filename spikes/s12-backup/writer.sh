#!/usr/bin/env bash
# Write load of S12: immutable files under a temporary name, renamed once
# complete, and only then the catalog row (file before catalog row, OP-15).
set -euo pipefail
bytes="${S12_FILE_BYTES:-4194304}"
mkdir -p /lake/tmp
i=0
while true; do
  tmp="/lake/tmp/part-$$-$i"
  head -c "$bytes" /dev/urandom > "$tmp"
  sum="$(sha256sum "$tmp" | cut -d' ' -f1)"
  mv "$tmp" "/lake/$sum.bin"
  # While the catalog is stopped for its archive the writer waits, like a service would.
  until psql -q -h "${S12_DB_HOST:-db}" -U s12 -d s12 -c "INSERT INTO catalog(sha, bytes) VALUES ('$sum', $bytes)" 2>/dev/null; do
    sleep 0.2
  done
  i=$((i + 1))
  sleep "${S12_PAUSE:-0.25}"
done
