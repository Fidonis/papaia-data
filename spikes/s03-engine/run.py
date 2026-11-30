"""S3: does the embedded engine and the stage-1 baseline carry the sizing?

Part A (AR-27): 50 million rows as content-addressed Parquet, DuckDB in memory
without a database file, memory limit 4 GB, 15 concurrent dashboard analyses,
p95 latency. Part B: stage-1 search (fixed grid, fixed seed) on 100,000 x 50
within 15 minutes on 8 cores; run twice to check equal numbers (ML-08, AR-20).

Usage: uv run --project ../common python run.py [--rows 50000000] [--part a|b|ab]
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import platform
import statistics
import threading
import time
from pathlib import Path

import duckdb
import numpy as np
import psutil
import pyarrow as pa
import pyarrow.parquet as pq
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from spikecommon.gen import sales_chunk, wide_classification

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
CHUNK = 2_000_000

QUERIES = [
    # Revenue per product group and month in one region (dashboard L1).
    """SELECT product_group, date_trunc('month', sale_date) AS m, sum(revenue) AS rev, count(*) AS n
       FROM lake WHERE region = $region GROUP BY ALL HAVING count(*) >= 5 ORDER BY 1, 2""",
    # Top products by quantity in one quarter.
    """SELECT product_id, sum(qty) AS q, count(*) AS n FROM lake
       WHERE sale_date >= CAST($quarter AS DATE) AND sale_date < CAST($quarter AS DATE) + INTERVAL 3 MONTH
       GROUP BY ALL HAVING count(*) >= 5 ORDER BY q DESC LIMIT 20""",
    # Store x group heat map with a filter.
    """SELECT store_id, product_group, avg(unit_price) AS p, count(*) AS n FROM lake
       WHERE discount < 0.1 AND region = $region GROUP BY ALL HAVING count(*) >= 5""",
    # Weekly series of one group.
    """SELECT date_trunc('week', sale_date) AS w, sum(revenue) AS rev, count(*) AS n FROM lake
       WHERE product_group = $grp GROUP BY ALL ORDER BY 1""",
]


def build_lake(rows: int) -> tuple[Path, str]:
    OUT.mkdir(exist_ok=True)
    marker = OUT / f"lake-{rows}.json"
    if marker.exists():
        info = json.loads(marker.read_text())
        return Path(info["path"]), info["sha256"]
    tmp = OUT / f"lake-{rows}.tmp.parquet"
    writer = None
    t0 = time.perf_counter()
    for start in range(0, rows, CHUNK):
        table = pa.Table.from_pandas(sales_chunk(start, min(CHUNK, rows - start)), preserve_index=False)
        if writer is None:
            writer = pq.ParquetWriter(tmp, table.schema, compression="zstd")
        writer.write_table(table, row_group_size=1_000_000)
    assert writer is not None
    writer.close()
    h = hashlib.sha256()
    with tmp.open("rb") as f:
        for block in iter(lambda: f.read(1 << 24), b""):
            h.update(block)
    digest = h.hexdigest()
    final = OUT / f"{digest}.parquet"
    tmp.rename(final)
    marker.write_text(json.dumps({"path": str(final), "sha256": digest}))
    print(f"lake written: {rows} rows, {final.stat().st_size / 1e9:.2f} GB, {time.perf_counter() - t0:.0f} s")
    return final, digest


def part_a(rows: int, concurrency: int, per_worker: int) -> dict[str, object]:
    path, digest = build_lake(rows)
    con = duckdb.connect(":memory:", config={"memory_limit": "4GB", "threads": 8})
    # Read-only view over the immutable file; no database file is written (OP-15).
    con.execute(f"CREATE VIEW lake AS SELECT * FROM read_parquet('{path}')")
    regions = ["Nord", "Sued", "Ost", "West", "Mitte"]
    groups = ["Werkzeug", "Garten", "Farben", "Elektro", "Holz"]
    quarters = ["2023-01-01", "2023-07-01", "2024-04-01", "2025-01-01"]
    rng = np.random.default_rng(3)
    # Warm-up once per query so that the measurement is the steady state.
    def params_for(q: str, region: str, quarter: str, grp: str) -> dict[str, str]:
        all_params = {"region": region, "quarter": quarter, "grp": grp}
        return {k: v for k, v in all_params.items() if f"${k}" in q}

    for q in QUERIES:
        con.execute(q, params_for(q, "Nord", "2024-01-01", "Holz")).fetchall()
    latencies: list[float] = []
    lock = threading.Lock()
    peak_rss = [0]

    def worker(wid: int) -> None:
        cur = con.cursor()
        local = np.random.default_rng([3, wid])
        for _ in range(per_worker):
            q = QUERIES[int(local.integers(len(QUERIES)))]
            params = params_for(
                q,
                regions[int(local.integers(5))],
                quarters[int(local.integers(4))],
                groups[int(local.integers(5))],
            )
            t = time.perf_counter()
            cur.execute(q, params).fetchall()
            dt = time.perf_counter() - t
            with lock:
                latencies.append(dt)

    stop = threading.Event()

    def sample() -> None:
        proc = psutil.Process()
        while not stop.is_set():
            peak_rss[0] = max(peak_rss[0], proc.memory_info().rss)
            time.sleep(0.05)

    sampler = threading.Thread(target=sample)
    sampler.start()
    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(concurrency) as ex:
        list(ex.map(worker, range(concurrency)))
    wall = time.perf_counter() - t0
    stop.set()
    sampler.join()
    del rng
    lat = sorted(latencies)
    p95 = lat[int(0.95 * (len(lat) - 1))]
    return {
        "rows": rows,
        "lake_sha256": digest,
        "lake_bytes": path.stat().st_size,
        "memory_limit": "4GB",
        "threads": 8,
        "concurrency": concurrency,
        "queries": len(lat),
        "p50_s": round(statistics.median(lat), 3),
        "p95_s": round(p95, 3),
        "max_s": round(lat[-1], 3),
        "wall_s": round(wall, 1),
        "peak_rss_gb": round(peak_rss[0] / 1e9, 2),
        "threshold_p95_s": 3.0,
        "passed": p95 < 3.0,
    }


def stage1_grid() -> list[tuple[str, object]]:
    return [
        ("logreg_C0.1", make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=500))),
        ("logreg_C1", make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=500))),
        ("rf_200_d12", RandomForestClassifier(200, max_depth=12, n_jobs=8, random_state=0)),
        ("rf_200_dNone", RandomForestClassifier(200, min_samples_leaf=5, n_jobs=8, random_state=0)),
        ("hgb_lr0.1", HistGradientBoostingClassifier(learning_rate=0.1, random_state=0)),
        ("hgb_lr0.05_l63", HistGradientBoostingClassifier(learning_rate=0.05, max_leaf_nodes=63, random_state=0)),
    ]


def run_stage1(df) -> dict[str, float]:  # type: ignore[no-untyped-def]
    x = df.drop(columns="target").to_numpy()
    y = df["target"].to_numpy()
    folds = StratifiedKFold(5, shuffle=True, random_state=20261117)
    scores: dict[str, float] = {}
    for name, model in stage1_grid():
        vals = []
        for tr, va in folds.split(x, y):
            m = __import__("sklearn.base", fromlist=["clone"]).clone(model)
            m.fit(x[tr], y[tr])
            vals.append(average_precision_score(y[va], m.predict_proba(x[va])[:, 1]))
        scores[name] = float(np.mean(vals))
    return scores


def part_b() -> dict[str, object]:
    os.environ.setdefault("OMP_NUM_THREADS", "8")
    df = wide_classification(100_000, 50)
    t0 = time.perf_counter()
    first = run_stage1(df)
    t1 = time.perf_counter()
    second = run_stage1(df)
    same = all(f"{first[k]:.6f}" == f"{second[k]:.6f}" for k in first)
    return {
        "rows": 100_000,
        "features": 50,
        "folds": 5,
        "grid": [n for n, _ in stage1_grid()],
        "wall_s_first_run": round(t1 - t0, 1),
        "threshold_s": 900,
        "passed": (t1 - t0) <= 900,
        "pr_auc": {k: round(v, 6) for k, v in first.items()},
        "repeat_equal_6_digits": same,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=50_000_000)
    ap.add_argument("--part", default="ab")
    ap.add_argument("--concurrency", type=int, default=15)
    ap.add_argument("--per-worker", type=int, default=20)
    args = ap.parse_args()
    result: dict[str, object] = {
        "host": {
            "system": platform.platform(),
            "machine": platform.machine(),
            "cpus": os.cpu_count(),
            "ram_gb": round(psutil.virtual_memory().total / 1e9, 1),
            "duckdb": duckdb.__version__,
        }
    }
    if "a" in args.part:
        result["part_a"] = part_a(args.rows, args.concurrency, args.per_worker)
    if "b" in args.part:
        result["part_b"] = part_b()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
