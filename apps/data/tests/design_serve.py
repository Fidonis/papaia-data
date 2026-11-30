"""Serve Data's console with the test doubles, for the kit's browser checks.

`pk-conform --design` (scripts/design-check.sh) and the screenshots of a pull
request need the console in a browser with a signed-in person. This builds
the service against the identity double of the tests, with the catalog of the
kit's reference system (installation "Musterfirma") plus the SQL source double
of the tests, signs one person with every Data role in once through the code
flow and writes the session cookie as a Playwright storage state. The store
holds the synthetic dataset "Auftraege" with a reviewed and a draft metric;
the person walks one project through the guided dialog to the handover, and
the paths of its steps are the samples of the page list row with placeholders
(`--samples`). It is a test tool: the keys are made per run, nothing is
stored, and it listens on the loopback address only.

Usage:
  uv run --locked python apps/data/tests/design_serve.py --port PORT --storage-state FILE \
      [--samples FILE]

The process serves until it is stopped; the samples are written first, then
the storage state, once the console answers and the person is signed in.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import httpx2
import uvicorn
from definitions_double import MemoryStore
from fastapi import FastAPI
from fastapi.testclient import TestClient
from identity_double import ISSUER, PERSON, PUBLIC, FakeClock, FakeIssuer, wire
from papaia_kit import contract_dir
from source_double import ToolServer, serve
from sql_double import REGIONS, ErpDouble, Rights
from test_sql_source import sql_entry
from test_studio_query import _metric, seed

from papaia_data.app import create_app
from papaia_data.definitions.model import Ref, metric_content
from papaia_data.definitions.store import NewVersion
from papaia_data.health import HealthMonitor

HOST = "127.0.0.1"
ROLES = ("data-member", "data-reviewer", "data-admin")
MIN_PORT, MAX_PORT = 1024, 65535
QUESTION = "Wie hoch ist der Auftragswert je Region?"
TITLE = "Auftragswert je Region"
_CSRF = re.compile(r'name="pk_csrf" value="([^"]+)"')
_STEP = re.compile(r"/projects/p-[0-9a-f]{16}/steps/[a-z]+")
STEPS = ("question", "dataset", "metric", "preview", "confirm", "handover")


def _reference_catalog() -> dict[str, Any]:
    raw = (contract_dir() / "shell" / "inputs" / "rs-anna-de-light.json").read_text("utf-8")
    catalog: dict[str, Any] = json.loads(raw)["catalog"]
    # The kit's test logo is an SVG, which Data never serves (raster only).
    catalog["branding"].pop("logo_sha256", None)
    return catalog


def _store() -> MemoryStore:
    """The synthetic dataset with its reviewed metric and a draft metric of the same person."""
    store = MemoryStore()
    seed(store)

    async def draft() -> None:
        content = metric_content(_metric(title="Anzahl Aufträge", aggregate="count", field=None))
        new = NewVersion(content, "internal", PERSON, (Ref("auftraege", 1),))
        await store.create("metric", "auftragsanzahl", new)

    asyncio.run(draft())
    return store


def build(root: Path, port: int, stack: ExitStack) -> tuple[FastAPI, FakeIssuer]:
    """The console and its identity double, to be served at http://127.0.0.1:<port>.

    The SQL source double runs until `stack` closes; the caller decides how long.
    """
    if not MIN_PORT <= port <= MAX_PORT:
        raise ValueError(f"port must be between {MIN_PORT} and {MAX_PORT}")
    folder = root / "platform"
    folder.mkdir(parents=True, exist_ok=True)
    catalog_file = folder / "services.json"
    clock = FakeClock()
    issuer = FakeIssuer(clock)
    issuer.person_roles = list(ROLES)

    async def up() -> bool:
        return True

    services = wire(
        HealthMonitor(database=up, identity=up, clock=clock),
        issuer,
        catalog_file=catalog_file,
        store=_store(),
    )
    # The SQL source double answers for the person with every region; it runs
    # on an ephemeral loopback port until the stack closes.
    erp = ErpDouble(rights={PERSON: Rights(frozenset(REGIONS))})
    server = ToolServer("mcp-mssql", services.sign_in.identity.keys, clock=clock, tools=erp.tools())
    serving = serve(server)
    address = next(serving)
    stack.callback(serving.close)  # runs the generator's shutdown of the server
    catalog = _reference_catalog()
    catalog["services"] = [*catalog["services"], sql_entry(address)]
    # The sources trust the issuer of the identity double, as in the dialog tests.
    catalog["identity"] = {**catalog["identity"], "issuer": ISSUER}
    catalog_file.write_text(json.dumps(catalog), encoding="utf-8")
    return create_app(services), issuer


def _submit(client: TestClient, path: str, **fields: str) -> str:
    """Send the form of the page at `path` as a browser does; the step it leads to."""
    page = client.get(path, headers={"Accept": "text/html"})
    token = _CSRF.search(page.text)
    if page.status_code != 200 or token is None:  # noqa: PLR2004 - HTTP status
        raise RuntimeError(f"{path} answered {page.status_code}")
    answer = client.post(path, data={"pk_csrf": token.group(1), **fields})
    target = answer.headers.get("location", "")
    if answer.status_code != 303 or not _STEP.fullmatch(target):  # noqa: PLR2004 - HTTP status
        raise RuntimeError(f"{path} answered {answer.status_code}")
    return target


def walk(client: TestClient) -> list[str]:
    """One project of the signed-in person walked to the handover; the path of each step."""
    question = _submit(client, "/ask", question=QUESTION)
    base = question.rsplit("/", 1)[0]
    _submit(client, f"{base}/dataset", dataset="auftraege")
    _submit(client, f"{base}/metric", metric="auftragswert", dimension="region")
    _submit(client, f"{base}/preview", title=TITLE)
    _submit(client, f"{base}/confirm")
    return [f"{base}/{step}" for step in STEPS]


def sign_in(client: TestClient, issuer: FakeIssuer) -> dict[str, str]:
    """Run the code flow in process; the cookies of the signed-in session."""
    started = client.get("/auth/login", params={"next": "/"})
    answer = issuer.authorize(started.headers["location"])
    finished = client.get("/auth/callback", params=answer)
    if finished.status_code != 303:  # noqa: PLR2004 - HTTP status
        raise RuntimeError(f"sign-in answered {finished.status_code}")
    return {cookie.name: cookie.value or "" for cookie in client.cookies.jar}


def storage_state(cookies: dict[str, str]) -> dict[str, Any]:
    """Playwright's storage state with the console's cookies for the loopback address.

    The cookies are `__Host-` cookies: host only, path `/` and `Secure`. The browser
    sends secure cookies to the loopback address over plain HTTP as well.
    """
    return {
        "cookies": [
            {
                "name": name,
                "value": value,
                "domain": HOST,
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
            for name, value in sorted(cookies.items())
        ],
        "origins": [],
    }


def _wait(base_url: str, seconds: float = 20) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if httpx2.get(base_url + "/healthz", timeout=1).status_code == 200:  # noqa: PLR2004
                return
        except httpx2.TransportError:
            pass
        time.sleep(0.2)
    raise RuntimeError("the console did not answer")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--storage-state", type=Path, required=True)
    parser.add_argument("--samples", type=Path, help="where the step paths of the project go")
    args = parser.parse_args(argv)
    with ExitStack() as stack:
        root = stack.enter_context(tempfile.TemporaryDirectory(prefix="data-design-"))
        app, issuer = build(Path(root), args.port, stack)
        base_url = f"http://{HOST}:{args.port}"
        # The session lives in the process: signing in through the app object
        # makes it valid for the server below as well.
        browser = TestClient(app, base_url=PUBLIC, follow_redirects=False)
        cookies = sign_in(browser, issuer)
        samples = walk(browser)
        if args.samples is not None:
            args.samples.write_text("\n".join(samples) + "\n", encoding="utf-8")
        server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=args.port, log_level="warning"))

        def ready() -> None:
            _wait(base_url)
            args.storage_state.write_text(json.dumps(storage_state(cookies)), encoding="utf-8")
            print(f"design-serve: {base_url} ready, signed in", flush=True)

        threading.Thread(target=ready, daemon=True).start()
        server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
