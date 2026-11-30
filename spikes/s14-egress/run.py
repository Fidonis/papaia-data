"""S14: does flow-egress carry SQL sources at 1 GB read, with TLS up to the source?

Uses the unchanged Flow image (papaia-flow:dev, the flow-egress entry point)
with the own configuration egress.json: one target-bound TCP forward per source.
Networks: the source network (database only) and an internal provider network
whose only way out is flow-egress. Client paths:
  direct:  client on the source network, straight to the database;
  egress:  client on the provider network, through the forward.
Both with TLS to the database (sslmode=require, server rejects plain TCP).
Three repetitions per path; the ratio of medians is the result.

All Docker objects are named papaia-data-s14-*; nothing else is touched.
Usage: python3 run.py [--rows 9000000] [--reps 3] [--mssql]
"""

from __future__ import annotations

import argparse
import json
import secrets
import statistics
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
P = "papaia-data-s14"
PG = "postgres:18.3"
FLOW = "papaia-flow:dev"
MSSQL = "mcr.microsoft.com/mssql/server:2022-latest"  # amd64 only: runs emulated on this host
# Throw-away administrator password of the throw-away source, generated per run, never stored.
MSSQL_PW = f"S14-{secrets.token_hex(12)}Aa1"
SRC_NET, PROV_NET = f"{P}-src", f"{P}-prov"
LABEL = ["--label", f"de.fidonis.module={P}"]


def docker(*args: str, check: bool = True) -> str:
    res = subprocess.run(["docker", *args], capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args)}\n{res.stderr}")
    return res.stdout


def teardown() -> None:
    ids = docker("ps", "-aq", "--filter", f"label=de.fidonis.module={P}").split()
    if ids:
        docker("rm", "-f", *ids)
    for n in (SRC_NET, PROV_NET):
        docker("network", "rm", n, check=False)
    vols = docker("volume", "ls", "-q", "--filter", f"label=de.fidonis.module={P}").split()
    if vols:
        docker("volume", "rm", *vols)


def setup(rows: int) -> dict[str, object]:
    teardown()
    docker("network", "create", "--internal", *LABEL, SRC_NET)
    docker("network", "create", "--internal", "--subnet", "10.231.141.0/24", *LABEL, PROV_NET)
    docker("run", "-d", "--name", f"{P}-pg", *LABEL, "--network", SRC_NET, "--network-alias", "pg-source",
           "-e", "POSTGRES_DB=src", "-e", "POSTGRES_USER=reader", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
           "-v", f"{HERE / 'pg-tls.sh'}:/opt/pg-tls.sh:ro", "--entrypoint", "/bin/bash", PG, "/opt/pg-tls.sh")
    for _ in range(200):
        if "accepting" in docker("exec", f"{P}-pg", "pg_isready", "-U", "reader", "-d", "src", check=False):
            break
        time.sleep(0.3)
    time.sleep(2)  # the entrypoint restarts the server once after init
    for _ in range(200):
        if "accepting" in docker("exec", f"{P}-pg", "pg_isready", "-U", "reader", "-d", "src", check=False):
            break
        time.sleep(0.3)
    t0 = time.perf_counter()
    docker("exec", f"{P}-pg", "psql", "-q", "-U", "reader", "-d", "src", "-c",
           "CREATE TABLE sales AS SELECT g AS id, md5(g::text) AS a, md5((g * 7)::text) AS b, "
           "(g % 1000) / 7.0 AS amount, timestamptz '2024-01-01' + g * interval '1 second' AS ts "
           f"FROM generate_series(1, {rows}) g")
    gen_s = time.perf_counter() - t0
    size = docker("exec", f"{P}-pg", "psql", "-At", "-U", "reader", "-d", "src", "-c",
                  "SELECT pg_total_relation_size('sales')").strip()
    docker("run", "-d", "--name", f"{P}-egress", *LABEL, "--network", PROV_NET, "--ip", "10.231.141.10",
           "-v", f"{HERE / 'egress.json'}:/etc/flow/egress.json:ro", FLOW, "flow-egress", "/etc/flow/egress.json")
    docker("network", "connect", SRC_NET, f"{P}-egress")
    time.sleep(2)
    return {"rows": rows, "table_bytes": int(size), "generate_s": round(gen_s, 1)}


def read_once(path: str) -> dict[str, object]:
    if path == "direct":
        net, host, port = SRC_NET, "pg-source", "5432"
    else:
        net, host, port = PROV_NET, "10.231.141.10", "15432"
    dsn = f"host={host} port={port} user=reader dbname=src sslmode=require"
    script = (
        f'psql "{dsn}" -At -c "SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid()"; '
        f's=$(date +%s.%N); psql "{dsn}" -c "COPY sales TO STDOUT" | wc -c; e=$(date +%s.%N); '
        'echo "$s $e"'
    )
    out = docker("run", "--rm", *LABEL, "--network", net, "--entrypoint", "/bin/bash", PG, "-c", script).split("\n")
    ssl_line, nbytes, times = out[0], int(out[1]), out[2].split()
    secs = float(times[1]) - float(times[0])
    return {"ssl": ssl_line, "bytes": nbytes, "s": round(secs, 2), "mb_s": round(nbytes / secs / 1e6, 1)}


def mssql_setup(rows: int) -> dict[str, object]:
    docker("run", "-d", "--name", f"{P}-mssql", *LABEL, "--platform", "linux/amd64", "--network", SRC_NET,
           "--network-alias", "mssql-source", "-e", "ACCEPT_EULA=Y", "-e", f"MSSQL_SA_PASSWORD={MSSQL_PW}", MSSQL)
    for _ in range(100):
        if "SQL Server is now ready" in subprocess.run(["docker", "logs", f"{P}-mssql"], capture_output=True, text=True).stdout:
            break
        time.sleep(2)
    time.sleep(5)
    t0 = time.perf_counter()
    sql = (
        "CREATE DATABASE src; "
        "EXEC('USE src; WITH n AS (SELECT TOP (" + str(rows) + ") ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) AS g "
        "FROM sys.all_objects a CROSS JOIN sys.all_objects b CROSS JOIN sys.all_objects c) "
        "SELECT g AS id, CONVERT(char(32), HASHBYTES(''MD5'', CAST(g AS varchar(20))), 2) AS a, "
        "CONVERT(char(32), HASHBYTES(''MD5'', CAST(g * 7 AS varchar(20))), 2) AS b, "
        "CAST((g % 1000) / 7.0 AS decimal(12,4)) AS amount, DATEADD(second, g % 86400000, CAST(''2024-01-01'' AS datetime2)) AS ts "
        "INTO dbo.sales FROM n')"
    )
    docker("exec", f"{P}-mssql", "/opt/mssql-tools18/bin/sqlcmd", "-S", "localhost", "-U", "sa", "-P", MSSQL_PW, "-C", "-N",
           "-b", "-Q", sql)
    return {"rows": rows, "generate_s": round(time.perf_counter() - t0, 1)}


def mssql_read_once(path: str) -> dict[str, object]:
    if path == "direct":
        net, server = SRC_NET, "mssql-source,1433"
    else:
        net, server = PROV_NET, "10.231.141.10,11433"
    tools = "/opt/mssql-tools18/bin"
    script = (
        f'{tools}/sqlcmd -S "{server}" -U sa -P "$PW" -N -C -h -1 -W -Q '
        '"SET NOCOUNT ON; SELECT encrypt_option FROM sys.dm_exec_connections WHERE session_id = @@SPID"; '
        f's=$(date +%s.%N); {tools}/bcp "SELECT * FROM src.dbo.sales" queryout /tmp/out.txt -c -S "{server}" '
        '-U sa -P "$PW" -u -Ym >/dev/null; e=$(date +%s.%N); stat -c %s /tmp/out.txt; echo "$s $e"'
    )
    out = docker("run", "--rm", *LABEL, "--platform", "linux/amd64", "--network", net, "-e", f"PW={MSSQL_PW}",
                 "--entrypoint", "/bin/bash", MSSQL, "-c", script).strip().split("\n")
    enc, nbytes, times = out[0].strip(), int(out[1]), out[2].split()
    secs = float(times[1]) - float(times[0])
    return {"encrypt_option": enc, "bytes": nbytes, "s": round(secs, 2), "mb_s": round(nbytes / secs / 1e6, 1)}


def plain_rejected() -> str:
    dsn = "host=10.231.141.10 port=15432 user=reader dbname=src sslmode=disable"
    res = subprocess.run(["docker", "run", "--rm", *LABEL, "--network", PROV_NET, "--entrypoint", "psql", PG, dsn, "-c", "SELECT 1"],
                         capture_output=True, text=True)
    return "rejected: " + res.stderr.strip().splitlines()[-1][:160] if res.returncode else "ACCEPTED (plain TCP)"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=9_000_000)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--mssql", action="store_true", help="measure MS SQL instead of PostgreSQL")
    a = ap.parse_args()
    if a.mssql:
        main_mssql(a.rows, a.reps)
        return
    out: dict[str, object] = {"flow_image": docker("image", "inspect", FLOW, "--format", "{{.Id}}").strip()}
    try:
        out["source"] = setup(a.rows)
        runs: dict[str, list[dict[str, object]]] = {"direct": [], "egress": []}
        for _ in range(a.reps):
            for path in ("direct", "egress"):
                runs[path].append(read_once(path))
        out["runs"] = runs
        out["plain_tcp_through_egress"] = plain_rejected()
        out["egress_log_tail"] = docker("logs", "--tail", "4", f"{P}-egress").strip().splitlines()
    finally:
        teardown()
    med = {p: statistics.median(r["mb_s"] for r in rs) for p, rs in runs.items()}  # type: ignore[misc]
    out["summary"] = {
        "median_mb_s": med,
        "ratio": round(med["egress"] / med["direct"], 3),
        "tls_all": all(str(r["ssl"]).startswith("t|") for rs in runs.values() for r in rs),
        "threshold": "egress >= 50 % of direct; TLS up to the source",
    }
    out["summary"]["passed"] = out["summary"]["ratio"] >= 0.5 and out["summary"]["tls_all"]  # type: ignore[index]
    print(json.dumps(out, indent=2))


def main_mssql(rows: int, reps: int) -> None:
    out: dict[str, object] = {"flow_image": docker("image", "inspect", FLOW, "--format", "{{.Id}}").strip(),
                              "note": "server and client run emulated (amd64 on arm64); only the ratio is meaningful"}
    try:
        teardown()
        docker("network", "create", "--internal", *LABEL, SRC_NET)
        docker("network", "create", "--internal", "--subnet", "10.231.141.0/24", *LABEL, PROV_NET)
        out["source"] = mssql_setup(rows)
        docker("run", "-d", "--name", f"{P}-egress", *LABEL, "--network", PROV_NET, "--ip", "10.231.141.10",
               "-v", f"{HERE / 'egress.json'}:/etc/flow/egress.json:ro", FLOW, "flow-egress", "/etc/flow/egress.json")
        docker("network", "connect", SRC_NET, f"{P}-egress")
        time.sleep(2)
        runs: dict[str, list[dict[str, object]]] = {"direct": [], "egress": []}
        for _ in range(reps):
            for path in ("direct", "egress"):
                runs[path].append(mssql_read_once(path))
        out["runs"] = runs
        out["egress_log_tail"] = docker("logs", "--tail", "2", f"{P}-egress").strip().splitlines()
    finally:
        teardown()
    med = {p: statistics.median(r["mb_s"] for r in rs) for p, rs in runs.items()}  # type: ignore[misc]
    out["summary"] = {
        "median_mb_s": med,
        "ratio": round(med["egress"] / med["direct"], 3),
        "tls_all": all(r["encrypt_option"] == "TRUE" for rs in runs.values() for r in rs),
        "threshold": "egress >= 50 % of direct; TLS up to the source",
    }
    out["summary"]["passed"] = out["summary"]["ratio"] >= 0.5 and out["summary"]["tls_all"]  # type: ignore[index]
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
