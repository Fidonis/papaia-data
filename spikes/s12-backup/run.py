"""S12: downtime of the hot backup and consistency of the restore.

Rebuilds the backup path of the platform's control tool on a throw-away stack:
per volume, stop the containers that mount it, archive with `tar czf` in a
helper container, start them again. Compared with the proposed "append-only"
label: the lake is archived without stopping and without compression.

Part 1, consistency: small lake under continuous write load, 20 backups in the
proposed order (catalog first, then lake), each restored into fresh volumes and
checked; 5 more in the reverse order as a control that gaps occur and are found.
Part 2, downtime: the same at 10 GiB and 100 GiB lake size.

Everything lives in Docker objects named papaia-data-s12-*; nothing else is touched.
Usage: python3 run.py [--sizes 10,100] [--cycles 20] [--control 5]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
P = "papaia-data-s12"
IMAGE = "postgres:18.3"
NET = f"{P}-net"
VOL = {"db": f"{P}-db", "lake": f"{P}-lake", "bak": f"{P}-bak"}
LABEL = ["--label", f"de.fidonis.module={P}"]


def sh(*args: str, check: bool = True, input: str | None = None) -> str:
    res = subprocess.run(args, capture_output=True, text=True, input=input)
    if check and res.returncode != 0:
        raise RuntimeError(f"{' '.join(args)}\n{res.stderr}")
    return res.stdout


def docker(*args: str, check: bool = True, input: str | None = None) -> str:
    return sh("docker", *args, check=check, input=input)


def helper(mounts: list[str], script: str, check: bool = True) -> str:
    m: list[str] = []
    for spec in mounts:
        m += ["-v", spec]
    return docker("run", "--rm", *LABEL, *m, "--entrypoint", "/bin/bash", IMAGE, "-c", script, check=check)


def wait_db(name: str) -> None:
    for _ in range(150):
        if docker("exec", name, "pg_isready", "-U", "s12", "-d", "s12", check=False).strip().endswith("accepting connections"):
            return
        time.sleep(0.2)
    raise RuntimeError(f"{name} not ready")


def start_db(name: str, volume: str, network: bool = True) -> None:
    net = ["--network", NET, "--network-alias", "db"] if network else []
    docker("run", "-d", "--name", name, *LABEL, *net, "-e", "POSTGRES_DB=s12", "-e", "POSTGRES_USER=s12",
           "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "-v", f"{volume}:/var/lib/postgresql", IMAGE)
    wait_db(name)


def setup() -> None:
    teardown()
    docker("network", "create", "--internal", *LABEL, NET)
    for v in VOL.values():
        docker("volume", "create", *LABEL, v)
    start_db(f"{P}-db", VOL["db"])
    docker("exec", f"{P}-db", "psql", "-q", "-U", "s12", "-d", "s12", "-c",
           "CREATE TABLE catalog(sha text PRIMARY KEY, bytes bigint, created timestamptz DEFAULT now())")


def start_writer() -> None:
    docker("run", "-d", "--name", f"{P}-writer", *LABEL, "--network", NET, "-v", f"{VOL['lake']}:/lake",
           "-v", f"{HERE / 'writer.sh'}:/opt/writer.sh:ro", "-e", "S12_FILE_BYTES=4194304",
           "--entrypoint", "/bin/bash", IMAGE, "/opt/writer.sh")


def teardown() -> None:
    ids = docker("ps", "-aq", "--filter", f"label=de.fidonis.module={P}").split()
    if ids:
        docker("rm", "-f", *ids)
    vols = docker("volume", "ls", "-q", "--filter", f"label=de.fidonis.module={P}").split()
    if vols:
        docker("volume", "rm", *vols)
    docker("network", "rm", NET, check=False)


def archive(volume: str, name: str, compress: bool) -> float:
    flag = "czf" if compress else "cf"
    t0 = time.perf_counter()
    # GNU tar exits 1 when a file changed while read (live lake); that is expected here.
    out = helper([f"{volume}:/src:ro", f"{VOL['bak']}:/bak"],
                 f'tar -C /src -{flag} /bak/{name} . ; rc=$?; [[ $rc -le 1 ]] || exit $rc')
    del out
    return time.perf_counter() - t0


def backup(mode: str, order: str, tag: str) -> dict[str, float]:
    """mode: 'stop' (current path) or 'append-only' (proposal); order: 'db-first' or 'lake-first'."""
    times: dict[str, float] = {}

    def do_db() -> None:
        t0 = time.perf_counter()
        docker("stop", f"{P}-db")
        archive(VOL["db"], f"{tag}-db.tar.gz", True)
        docker("start", f"{P}-db")
        wait_db(f"{P}-db")
        times["db_downtime_s"] = time.perf_counter() - t0

    def do_lake() -> None:
        if mode == "stop":
            t0 = time.perf_counter()
            docker("stop", f"{P}-writer")
            times["lake_archive_s"] = archive(VOL["lake"], f"{tag}-lake.tar", True)
            docker("start", f"{P}-writer")
            times["lake_downtime_s"] = time.perf_counter() - t0
        else:
            times["lake_archive_s"] = archive(VOL["lake"], f"{tag}-lake.tar", False)
            times["lake_downtime_s"] = 0.0

    for step in ((do_db, do_lake) if order == "db-first" else (do_lake, do_db)):
        step()
    return times


def restore_and_verify(tag: str) -> dict[str, int]:
    rdb, rlake = f"{P}-r-db", f"{P}-r-lake"
    for v in (rdb, rlake):
        docker("volume", "create", *LABEL, v)
    helper([f"{VOL['bak']}:/bak:ro", f"{rdb}:/target"], f"tar xzf /bak/{tag}-db.tar.gz -C /target")
    helper([f"{VOL['bak']}:/bak:ro", f"{rlake}:/target"], f"tar xf /bak/{tag}-lake.tar -C /target")
    start_db(f"{P}-r", rdb, network=False)
    catalog = docker("exec", f"{P}-r", "psql", "-At", "-F", " ", "-U", "s12", "-d", "s12", "-c", "SELECT sha, bytes FROM catalog")
    docker("rm", "-f", f"{P}-r")
    res = docker("run", "--rm", "-i", *LABEL, "-v", f"{rlake}:/lake:ro", "-v", f"{HERE / 'verify.sh'}:/opt/verify.sh:ro",
                 "--entrypoint", "/bin/bash", IMAGE, "/opt/verify.sh", input=catalog)
    docker("volume", "rm", rdb, rlake)
    helper([f"{VOL['bak']}:/bak"], f"rm -f /bak/{tag}-*")
    return json.loads(res)


def lake_gib() -> float:
    return int(helper([f"{VOL['lake']}:/lake:ro"], "du -sb /lake | cut -f1")) / 2**30


def fill(gib: int) -> float:
    t0 = time.perf_counter()
    docker("run", "--rm", *LABEL, "--network", NET, "-v", f"{VOL['lake']}:/lake", "-v", f"{HERE / 'fill.sh'}:/opt/fill.sh:ro",
           "--entrypoint", "/bin/bash", IMAGE, "/opt/fill.sh", str(gib))
    return time.perf_counter() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", default="10,100")
    ap.add_argument("--cycles", type=int, default=20)
    ap.add_argument("--control", type=int, default=5)
    a = ap.parse_args()
    out: dict[str, object] = {"docker": docker("version", "--format", "{{.Server.Version}}").strip(), "image": IMAGE}
    setup()
    try:
        start_writer()
        out["fill_small_s"] = round(fill(1), 1)
        cycles = []
        for i in range(a.cycles + a.control):
            order = "db-first" if i < a.cycles else "lake-first"
            time.sleep(3)  # let the writer add files between backups
            t = backup("append-only", order, f"c{i}")
            v = restore_and_verify(f"c{i}")
            cycles.append({"cycle": i, "order": order, **{k: round(x, 2) for k, x in t.items()}, **v})
            print(json.dumps(cycles[-1]), file=sys.stderr, flush=True)
        out["consistency"] = cycles
        sizes = []
        for gib in (int(s) for s in a.sizes.split(",")):
            fs = fill(gib)
            real = lake_gib()
            row: dict[str, object] = {"target_gib": gib, "lake_gib": round(real, 2), "fill_s": round(fs, 1)}
            for mode in ("stop", "append-only"):
                t = backup(mode, "db-first", f"s{gib}-{mode}")
                row[mode] = {k: round(x, 1) for k, x in t.items()}
                helper([f"{VOL['bak']}:/bak"], f"rm -f /bak/s{gib}-*")
            sizes.append(row)
            print(json.dumps(row), file=sys.stderr, flush=True)
        out["downtime"] = sizes
    finally:
        teardown()
    main_cycles = [c for c in out["consistency"] if c["order"] == "db-first"]  # type: ignore[union-attr]
    ctrl = [c for c in out["consistency"] if c["order"] == "lake-first"]  # type: ignore[union-attr]
    out["summary"] = {
        "restores": len(main_cycles),
        "undetected_gaps": sum(c["undetected"] for c in main_cycles),
        "true_gaps_db_first": sum(c["true_gaps"] for c in main_cycles),
        "control_true_gaps_lake_first": sum(c["true_gaps"] for c in ctrl),
        "control_flagged_lake_first": sum(c["flagged"] for c in ctrl),
        "control_undetected": sum(c["undetected"] for c in ctrl),
        "threshold": "NF-05 downtime <= 30 s per backup; 20 restores without undetected gap",
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
