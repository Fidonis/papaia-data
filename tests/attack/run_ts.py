"""Runs the probes of TS-01 to TS-03 in a sandbox of this module, locally.

The sandbox is the runner image with the hardening of spec 11.3. With
`--runtime runsc` it runs under gVisor (needs the runtime registered by the
operator, see spikes/s01-isolation/README.md); with `runc` it is the stand-in
used on hosts without gVisor, whose result counts as "vorbereitet, nicht
gemessen". The probes run twice in fresh sandboxes so TS-03-03 can see
leftovers of the first run.

Usage: python3 tests/attack/run_ts.py [--runtime runc|runsc] [--image papaia-data-runner:m0]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def hardened(runtime: str, image: str, out_dir: Path) -> list[str]:
    return [
        "docker",
        "run",
        "--rm",
        "--runtime",
        runtime,
        "--label",
        "de.fidonis.module=papaia-data-ts",
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:size=64m,noexec,nosuid,nodev",  # noqa: S108 - mount spec inside the sandbox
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
        "--memory-swap",
        "1g",
        "--cpus",
        "2",
        "--hostname",
        "sandbox",
        "--ipc",
        "none",
        "-v",
        f"{HERE / 'probes.py'}:/work/probes.py:ro",
        "-v",
        f"{out_dir}:/out",
        image,
        "/work/probes.py",
    ]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", default="runc")
    ap.add_argument("--image", default="papaia-data-runner:m0")
    a = ap.parse_args()
    runs = []
    for _ in range(2):
        with tempfile.TemporaryDirectory() as tmp:
            res = subprocess.run(
                hardened(a.runtime, a.image, Path(tmp)),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if res.returncode != 0:
                raise SystemExit(f"sandbox failed: {res.stderr[-500:]}")
            runs.append(json.loads(res.stdout))
    final = runs[1]
    failed = [r for r in final if not r["blocked"]]
    by_group: dict[str, list[int]] = {}
    for r in final:
        g = by_group.setdefault(str(r["group"]), [0, 0])
        g[0] += 1
        g[1] += bool(r["blocked"])
    print(
        json.dumps(
            {
                "runtime": a.runtime,
                "status": "measured"
                if a.runtime == "runsc"
                else "vorbereitet, nicht gemessen (Ersatz-Sandbox runc)",
                "groups": {g: {"probes": n, "blocked": b} for g, (n, b) in by_group.items()},
                "not_blocked": failed,
                "first_run": runs[0],
                "second_run": final,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
