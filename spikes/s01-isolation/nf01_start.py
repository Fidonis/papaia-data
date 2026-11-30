"""NF-01: runner start from allocation to the first line of code, 500 starts.

Time from issuing `docker run` (image present) to the first line the script
prints, measured on the host. Hardening as in the attack tests.
Usage: python3 nf01_start.py [--runtime runc|runsc] [--starts 500]
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time

IMAGE = "papaia-data-runner:m0"


def start_once(runtime: str) -> float:
    cmd = [
        "docker",
        "run",
        "--rm",
        "--runtime",
        runtime,
        "--label",
        "de.fidonis.module=papaia-data-s01",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        "65534:65534",
        "--pids-limit",
        "256",
        "--memory",
        "1g",
        IMAGE,
        "-c",
        "print('first-line', flush=True)",
    ]
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert proc.stdout is not None
    line = proc.stdout.readline()
    t = time.perf_counter() - t0
    proc.wait(timeout=60)
    if not line.startswith("first-line"):
        raise RuntimeError(proc.stderr.read() if proc.stderr else "no output")
    return t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", default="runc")
    ap.add_argument("--starts", type=int, default=500)
    a = ap.parse_args()
    times = sorted(start_once(a.runtime) for _ in range(a.starts))
    p95 = times[int(0.95 * (len(times) - 1))]
    print(
        json.dumps(
            {
                "runtime": a.runtime,
                "starts": len(times),
                "p50_s": round(statistics.median(times), 3),
                "p95_s": round(p95, 3),
                "max_s": round(times[-1], 3),
                "threshold_p95_s": 5.0,
                "status": "measured"
                if a.runtime.startswith("runsc")
                else "Vergleichswert runc, nicht die Sandbox",
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
