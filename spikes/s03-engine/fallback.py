"""S3 fallback stage: pre-aggregated tables per dashboard, same 15-way load.

Builds two daily aggregates from the 50-million-row lake once (counted as
refresh time) and runs the same four dashboard questions against them.
Usage: uv run --project ../common python fallback.py
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import threading
import time

import duckdb
import numpy as np

import run

AGG_QUERIES = [
    """SELECT product_group, date_trunc('month', d) AS m, sum(rev) AS rev, sum(n) AS n
       FROM agg_store WHERE region = $region GROUP BY ALL HAVING sum(n) >= 5 ORDER BY 1, 2""",
    """SELECT product_id, sum(q) AS q, sum(n) AS n FROM agg_product
       WHERE d >= CAST($quarter AS DATE) AND d < CAST($quarter AS DATE) + INTERVAL 3 MONTH
       GROUP BY ALL HAVING sum(n) >= 5 ORDER BY q DESC LIMIT 20""",
    """SELECT store_id, product_group, sum(price_sum) / sum(n) AS p, sum(n) AS n FROM agg_store
       WHERE low_discount AND region = $region GROUP BY ALL HAVING sum(n) >= 5""",
    """SELECT date_trunc('week', d) AS w, sum(rev) AS rev, sum(n) AS n FROM agg_store
       WHERE product_group = $grp GROUP BY ALL ORDER BY 1""",
]


def main() -> None:
    path, digest = run.build_lake(50_000_000)
    con = duckdb.connect(":memory:", config={"memory_limit": "4GB", "threads": 8})
    con.execute(f"CREATE VIEW lake AS SELECT * FROM read_parquet('{path}')")
    t0 = time.perf_counter()
    con.execute(
        """CREATE TABLE agg_store AS SELECT CAST(sale_date AS DATE) AS d, store_id, region, product_group,
           discount < 0.1 AS low_discount, sum(revenue) AS rev, sum(unit_price) AS price_sum, count(*) AS n
           FROM lake GROUP BY ALL"""
    )
    con.execute(
        """CREATE TABLE agg_product AS SELECT CAST(sale_date AS DATE) AS d, product_id, sum(qty) AS q,
           count(*) AS n FROM lake GROUP BY ALL"""
    )
    refresh = time.perf_counter() - t0
    sizes = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("agg_store", "agg_product")}
    lat: list[float] = []
    lock = threading.Lock()

    def params(q: str, wid_rng: np.random.Generator) -> dict[str, str]:
        p = {
            "region": ["Nord", "Sued", "Ost", "West", "Mitte"][int(wid_rng.integers(5))],
            "quarter": ["2023-01-01", "2023-07-01", "2024-04-01", "2025-01-01"][int(wid_rng.integers(4))],
            "grp": ["Werkzeug", "Garten", "Farben", "Elektro", "Holz"][int(wid_rng.integers(5))],
        }
        return {k: v for k, v in p.items() if f"${k}" in q}

    def worker(wid: int) -> None:
        cur = con.cursor()
        rng = np.random.default_rng([3, wid])
        for _ in range(20):
            q = AGG_QUERIES[int(rng.integers(len(AGG_QUERIES)))]
            t = time.perf_counter()
            cur.execute(q, params(q, rng)).fetchall()
            with lock:
                lat.append(time.perf_counter() - t)

    for q in AGG_QUERIES:
        con.execute(q, params(q, np.random.default_rng(0))).fetchall()
    with cf.ThreadPoolExecutor(15) as ex:
        list(ex.map(worker, range(15)))
    lat.sort()
    p95 = lat[int(0.95 * (len(lat) - 1))]
    print(json.dumps({
        "lake_sha256": digest,
        "aggregate_rows": sizes,
        "refresh_s": round(refresh, 1),
        "queries": len(lat),
        "p50_s": round(lat[len(lat) // 2], 3),
        "p95_s": round(p95, 3),
        "max_s": round(lat[-1], 3),
        "threshold_p95_s": 3.0,
        "passed": p95 < 3.0,
    }, indent=2))


if __name__ == "__main__":
    main()
