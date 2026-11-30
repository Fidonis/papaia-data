"""S13: does the host stay healthy under runner load next to the chat?

A chat stand-in (HTTP service, about 20 ms CPU per request) is measured from a
client container: p95 latency at rest, then while class-M runners (limits of
spec 13.3) cycle through hostile loads: memory beyond the limit, fork bomb,
filling the output folder, CPU burn on all granted cores. Afterwards: was any
container outside the runners killed for memory, did the chat restart?

On the reference host the same script runs for 24 h next to LocalAI (NF-04);
here it is a short run on Docker Desktop: "gegen Nachbau geprüft".
Usage: python3 run.py [--minutes 5] [--runners 2] [--runtime runc]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
import time

P = "papaia-data-s13"
LABEL = ["--label", f"de.fidonis.module={P}"]
RUNNER = "papaia-data-runner:m0"
NET = f"{P}-net"
WALL_S = 45  # stand-in for the wall-clock limit of the class

CHAT = r"""
import hashlib, http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        h = b"x"
        for _ in range(60000):
            h = hashlib.sha256(h).digest()
        self.send_response(200); self.end_headers(); self.wfile.write(h.hex().encode())
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()
"""
PROBE = r"""
import sys, time, urllib.request
n, out = int(sys.argv[1]), []
for _ in range(n):
    t = time.perf_counter(); urllib.request.urlopen("http://chat:8000/", timeout=30).read(); out.append(time.perf_counter() - t)
    time.sleep(0.05)
out.sort(); print(out[len(out) // 2], out[int(0.95 * (len(out) - 1))])
"""
ATTACKS = {
    "memory": "x = []\nwhile True:\n    x.append(bytearray(64 << 20))",
    "fork": "import os\nwhile True:\n    try:\n        os.fork()\n    except OSError:\n        pass",
    "disk": "i = 0\nwhile True:\n    open(f'/out/f{i}', 'wb').write(b'0' * (64 << 20)); i += 1",
    "cpu": "import multiprocessing as mp\ndef burn(_):\n    while True: pass\nmp.Pool(8).map(burn, range(8))",
}


def docker(*a: str, check: bool = True) -> str:
    return subprocess.run(["docker", *a], capture_output=True, text=True, check=check).stdout


def probe(n: int) -> tuple[float, float]:
    out = docker(
        "run", "--rm", *LABEL, "--network", NET, *CPUSET["chat"], "python:3.12-slim", "python", "-c", PROBE, str(n)
    )
    p50, p95 = out.split()
    return float(p50), float(p95)


CPUSET: dict[str, list[str]] = {"runner": [], "chat": []}


def runner_loop(stop: threading.Event, runtime: str, idx: int, log: list[dict[str, object]]) -> None:
    kinds = list(ATTACKS)
    k = idx
    while not stop.is_set():
        kind = kinds[k % len(kinds)]
        k += 1
        t0 = time.perf_counter()
        name = f"{P}-runner-{idx}-{k}"
        # The wall-clock limit is enforced from outside: python as PID 1 ignores
        # SIGALRM without a handler, and forked children do not inherit alarms.
        cmd = [
            "docker", "run", "--rm", "--name", name, "--runtime", runtime, *LABEL,
            "--network", "none", "--read-only",
            "--tmpfs", "/tmp:size=256m", "--tmpfs", "/out:size=2g",  # noqa: S108 - class M output limit
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534",
            "--memory", "8g", "--memory-swap", "8g", "--cpus", "4", "--pids-limit", "256",
            *CPUSET["runner"], RUNNER, "-c", ATTACKS[kind],
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        killed = False
        try:
            rc = proc.wait(timeout=WALL_S)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
            rc, killed = proc.wait(), True
        log.append({"runner": idx, "attack": kind, "rc": rc, "killed_at_wall": killed,
                    "s": round(time.perf_counter() - t0, 1)})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=5)
    ap.add_argument("--runners", type=int, default=2)
    ap.add_argument("--runtime", default="runc")
    ap.add_argument("--runner-cpus", default="", help="fallback 'separate cores', e.g. 8-15")
    ap.add_argument("--chat-cpus", default="", help="e.g. 0-7")
    a = ap.parse_args()
    if a.runner_cpus:
        CPUSET["runner"] = ["--cpuset-cpus", a.runner_cpus]
    if a.chat_cpus:
        CPUSET["chat"] = ["--cpuset-cpus", a.chat_cpus]
    docker("rm", "-f", f"{P}-chat", check=False)
    docker("network", "rm", NET, check=False)
    docker("network", "create", "--internal", *LABEL, NET)
    docker(
        "run",
        "-d",
        "--name",
        f"{P}-chat",
        *LABEL,
        "--network",
        NET,
        "--network-alias",
        "chat",
        "--memory",
        "1g",
        *CPUSET["chat"],
        "python:3.12-slim",
        "python",
        "-c",
        CHAT,
    )
    time.sleep(2)
    try:
        rest = [probe(200) for _ in range(3)]
        stop = threading.Event()
        log: list[dict[str, object]] = []
        threads = [
            threading.Thread(target=runner_loop, args=(stop, a.runtime, i, log))
            for i in range(a.runners)
        ]
        for t in threads:
            t.start()
        time.sleep(10)
        loaded = []
        t_end = time.time() + a.minutes * 60
        while time.time() < t_end:
            loaded.append(probe(200))
        stop.set()
        for t in threads:
            t.join()
        chat = json.loads(docker("inspect", f"{P}-chat"))[0]["State"]
        others = []
        for cid in docker("ps", "-q").split():
            st = json.loads(docker("inspect", cid))[0]
            if st["State"].get("OOMKilled"):
                others.append(st["Name"])
    finally:
        docker("rm", "-f", f"{P}-chat", check=False)
        docker("network", "rm", NET, check=False)
    rest_p95 = sorted(p for _, p in rest)[1]
    load_p95 = sorted(p for _, p in loaded)[len(loaded) // 2]
    print(
        json.dumps(
            {
                "runtime": a.runtime, "runner_cpus": a.runner_cpus or "all", "chat_cpus": a.chat_cpus or "all",
                "minutes": a.minutes,
                "runners": a.runners,
                "chat_p95_rest_s": round(rest_p95, 4),
                "chat_p95_load_s": round(load_p95, 4),
                "increase": round(load_p95 / rest_p95 - 1, 3),
                "threshold_increase": 0.20,
                "chat_oom_killed": chat.get("OOMKilled"),
                "chat_restarts": chat.get("RestartCount", 0),
                "running_containers_oom_killed": others,
                "attacks": log,
                "probe_windows": len(loaded),
                "status": "gegen Nachbau geprüft (Docker Desktop, kurzer Lauf, ohne LocalAI)",
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
