"""Static server for the browser test of S5, bound to 127.0.0.1, every answer with a strict CSP.

The policy has no 'unsafe-eval' and no 'unsafe-inline'; the scripts are
bundled into one file served from the same origin. Usage: python3 serve_csp.py PORT
"""

from __future__ import annotations

import http.server
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CSP = (
    "default-src 'none'; "
    "script-src 'self'; "
    "connect-src 'self'; img-src 'self' data:; style-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
PAGE = f"""<!doctype html><html><head><meta charset="utf-8"><title>s05</title>
<script type="module" src="/web/bundle.js"></script></head><body></body></html>"""


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):  # type: ignore[no-untyped-def]
        super().__init__(*a, directory=str(ROOT), **kw)

    def end_headers(self) -> None:
        self.send_header("Content-Security-Policy", CSP)
        super().end_headers()

    def do_GET(self) -> None:
        if self.path.startswith("/page.html"):
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/specs/"):
            self.path = "/web" + self.path
        super().do_GET()

    def log_message(self, *a) -> None:  # type: ignore[no-untyped-def]
        pass


if __name__ == "__main__":
    print(CSP, flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
