#!/usr/bin/env bash
# S5 browser test: headless Chrome against the local CSP server, once with the
# expression interpreter and once without it (control, must fail).
# Uses its own throw-away profile directory, never the user's profile.
set -euo pipefail
cd "$(dirname "$0")"
chrome="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
port="${PORT:-56505}"
profile="$(mktemp -d)"
node compile.mjs >/dev/null
node_modules/.bin/esbuild web/main.js --bundle --format=esm --log-level=warning --outfile=web/bundle.js
python3 serve_csp.py "$port" > out-csp.txt &
server=$!
trap 'kill "$server"; rm -rf "$profile"' EXIT
sleep 1
run() {
  "$chrome" --headless=new --disable-gpu --no-first-run --user-data-dir="$profile" \
    --virtual-time-budget=15000 --dump-dom "http://127.0.0.1:$port/page.html?interpreter=$1" 2>/dev/null \
    | sed -n 's/.*<pre id="result">\(.*\)<\/pre>.*/\1/p'
}
with="$(run 1)"
without="$(run 0)"
printf '{"csp": "%s", "chrome": "%s", "with_interpreter": %s, "without_interpreter": %s}\n' \
  "$(head -1 out-csp.txt | sed "s/'/'/g")" "$("$chrome" --version)" "${with:-null}" "${without:-null}"
