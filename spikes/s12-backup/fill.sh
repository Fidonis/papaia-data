#!/usr/bin/env bash
# Fills the lake up to a target size with incompressible files of 256 MiB
# (zstd Parquet is close to incompressible). Each file is a random base plus a
# random tail, so every file has its own hash at disk speed.
set -euo pipefail
target_gib="$1"
mkdir -p /lake/tmp
[[ -f /lake/tmp/base ]] || head -c 268435424 /dev/urandom > /lake/tmp/base
have=$(du -s -BG /lake | cut -dG -f1)
while (( have < target_gib )); do
  tmp="/lake/tmp/fill-$RANDOM-$have"
  { cat /lake/tmp/base; head -c 32 /dev/urandom; } > "$tmp"
  sum="$(sha256sum "$tmp" | cut -d' ' -f1)"
  mv "$tmp" "/lake/$sum.bin"
  psql -q -h db -U s12 -d s12 -c "INSERT INTO catalog(sha, bytes) VALUES ('$sum', 268435456)"
  have=$(du -s -BG /lake | cut -dG -f1)
done
rm -f /lake/tmp/base
