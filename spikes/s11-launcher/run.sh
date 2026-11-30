#!/usr/bin/env bash
# S11: launcher with runtime access versus everything else without it.
# Starts the launcher (the only container with the Engine socket, no network),
# runs the client (stand-in for data-control: no Engine socket, no network,
# only the launcher socket), runs the attack probes in a runner started by
# the launcher path, and checks that no container of the spike is left over.
# Usage: ./run.sh [runc|runsc] [runs]
set -euo pipefail
cd "$(dirname "$0")"
runtime="${1:-runc}"
runs="${2:-1000}"
p=papaia-data-s11
cleanup() {
  docker rm -f "$p-launcher" >/dev/null 2>&1 || true
  docker volume rm "$p-sock" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cleanup
docker volume create --label "de.fidonis.module=$p" "$p-sock" >/dev/null
docker run -d --name "$p-launcher" --label "de.fidonis.module=$p" --network none --read-only \
  --cap-drop ALL --security-opt no-new-privileges -e "LAUNCHER_RUNTIME=$runtime" \
  -v /var/run/docker.sock:/var/run/docker.sock -v "$p-sock:/run/launcher" \
  -v "$PWD/launcher.py:/opt/launcher.py:ro" python:3.12-slim python -u /opt/launcher.py >/dev/null
for _ in $(seq 1 50); do
  docker logs "$p-launcher" 2>&1 | grep -q listening && break
  sleep 0.2
done
client_out="$(docker run --rm --label "de.fidonis.module=$p" --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 0:0 -v "$p-sock:/run/launcher" \
  -v "$PWD/client.py:/opt/client.py:ro" python:3.12-slim python /opt/client.py "$runs")"
# The client container: is there any way to the Engine API from it?
client_engine="$(docker run --rm --network none --read-only -v "$p-sock:/run/launcher" python:3.12-slim \
  python -c "import os; print([p for p in ('/var/run/docker.sock','/run/docker.sock') if os.path.exists(p)])")"
launcher_id="$(docker inspect -f '{{.Id}}' "$p-launcher" | cut -c1-12)"
leftover="$(docker ps -aq --filter label=de.fidonis.module=papaia-data-s11 | grep -vc "$launcher_id" || true)"
printf '{"runtime": "%s", "client": %s, "engine_socket_in_client": "%s", "leftover_containers": %s}\n' \
  "$runtime" "$client_out" "$client_engine" "$leftover"
