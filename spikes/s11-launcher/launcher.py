"""Launcher prototype of spike S11 (SE-19): the only holder of the runtime socket.

Listens on a Unix socket (no TCP port) for one JSON request per connection:
{"run_id": uuid4, "class": "S"|"M"|"L", "image": "<allow-listed name>",
 "slice": "<sha256 hex>"}. Anything else is rejected with a reason code. The
container is created through the Engine API with a fixed host configuration:
no network, read-only root, no capabilities, no-new-privileges, unprivileged
user, limits per class; the launcher has no data access and mounts nothing
but a tmpfs. Concurrency per class as in spec 13.3.
Standard library only.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import socketserver
import threading
import time
from typing import Any

ENGINE = "/var/run/docker.sock"
LISTEN = os.environ.get("LAUNCHER_SOCKET", "/run/launcher/launcher.sock")
RUNTIME = os.environ.get("LAUNCHER_RUNTIME", "runc")
IMAGES = {"runner": "papaia-data-runner:m0"}
CLASSES = {  # memory bytes, nano CPUs, pids, wall seconds, parallel runners
    "S": (4 << 30, 2_000_000_000, 256, 600, 1),
    "M": (8 << 30, 4_000_000_000, 256, 900, 2),
    "L": (16 << 30, 8_000_000_000, 512, 1800, 4),
}
UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SEEN: set[str] = set()
LOCK = threading.Lock()
SLOTS = {k: threading.Semaphore(v[4]) for k, v in CLASSES.items()}


class Engine(http.client.HTTPConnection):
    def __init__(self, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(ENGINE)


def api(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 60) -> tuple[int, Any]:
    c = Engine(timeout)
    c.request(method, path, body=json.dumps(body) if body is not None else None,
              headers={"Content-Type": "application/json"})
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, json.loads(raw) if raw else None


def validate(req: Any) -> str | None:
    if not isinstance(req, dict) or set(req) != {"run_id", "class", "image", "slice"}:
        return "fields"
    if not isinstance(req["run_id"], str) or not UUID4.fullmatch(req["run_id"]):
        return "run_id"
    # Type first: an unhashable value must not reach the membership test.
    if not isinstance(req["class"], str) or req["class"] not in CLASSES:
        return "class"
    if not isinstance(req["image"], str) or req["image"] not in IMAGES:
        return "image"
    if not isinstance(req["slice"], str) or not SHA256.fullmatch(req["slice"]):
        return "slice"
    with LOCK:
        if req["run_id"] in SEEN:
            return "duplicate"
        SEEN.add(req["run_id"])
    return None


def run(req: dict[str, str]) -> dict[str, Any]:
    mem, cpus, pids, wall, _ = CLASSES[req["class"]]
    host = {
        "Runtime": RUNTIME,
        "NetworkMode": "none",
        "ReadonlyRootfs": True,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges"],
        "Memory": mem,
        "MemorySwap": mem,
        "NanoCpus": cpus,
        "PidsLimit": pids,
        "IpcMode": "none",
        "Tmpfs": {"/tmp": "size=256m,noexec,nosuid,nodev"},  # noqa: S108
        "AutoRemove": False,
        "Privileged": False,
    }
    spec = {
        "Image": IMAGES[req["image"]],
        "User": "65534:65534",
        "Hostname": "sandbox",
        "Env": [],
        "Cmd": ["-c", f"print('run {req['run_id']} slice {req['slice'][:12]}')"],
        "Labels": {"de.fidonis.module": "papaia-data-s11", "run_id": req["run_id"]},
        "HostConfig": host,
        "NetworkDisabled": True,
    }
    t_wait = time.perf_counter()
    with SLOTS[req["class"]]:
        waited = time.perf_counter() - t_wait
        t0 = time.perf_counter()
        status, created = api(
            "POST", f"/containers/create?name=papaia-data-s11-{req['run_id']}", spec
        )
        if status != 201:
            return {"ok": False, "code": "create_failed"}
        cid = created["Id"]
        try:
            api("POST", f"/containers/{cid}/start")
            # Wall clock enforced here, from outside: signals inside the runner
            # do not end a process tree whose PID 1 has no handler (found in S13).
            try:
                _, waitres = api("POST", f"/containers/{cid}/wait?condition=not-running", timeout=wall)
                exit_code = waitres.get("StatusCode", -1)
            except TimeoutError:
                api("POST", f"/containers/{cid}/kill")
                exit_code = 137
        finally:
            api("DELETE", f"/containers/{cid}?force=true")
        return {
            "ok": exit_code == 0,
            "exit": exit_code,
            "queue_s": round(waited, 3),
            "run_s": round(time.perf_counter() - t0, 3),
        }


class Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        line = self.rfile.readline(4096)
        try:
            req = json.loads(line)
        except ValueError:
            req = None
        try:
            reason = validate(req)
            res = {"ok": False, "code": f"rejected:{reason}"} if reason else run(req)
        except Exception:  # noqa: BLE001 - never die silently; the client gets a code
            res = {"ok": False, "code": "rejected:internal"}
        self.wfile.write(json.dumps(res).encode() + b"\n")


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == "__main__":
    if os.path.exists(LISTEN):
        os.unlink(LISTEN)
    srv = Server(LISTEN, Handler)
    os.chmod(LISTEN, 0o660)
    print("launcher listening on", LISTEN, "runtime", RUNTIME, flush=True)
    srv.serve_forever()
