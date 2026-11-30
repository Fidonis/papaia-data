#!/usr/bin/env bash
# Starts PostgreSQL with TLS only for TCP clients. The certificate is created
# inside the container at start and never leaves it.
set -euo pipefail
dir=/var/lib/postgresql/tls
mkdir -p "$dir"
if [[ ! -f "$dir/server.crt" ]]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=pg-source" \
    -keyout "$dir/server.key" -out "$dir/server.crt" 2>/dev/null
  chown -R postgres:postgres "$dir"
  chmod 600 "$dir/server.key"
fi
cat > /tmp/hba.conf <<'HBA'
local all all trust
hostssl all all 0.0.0.0/0 trust
hostnossl all all 0.0.0.0/0 reject
HBA
exec docker-entrypoint.sh postgres -c ssl=on -c "ssl_cert_file=$dir/server.crt" \
  -c "ssl_key_file=$dir/server.key" -c hba_file=/tmp/hba.conf
