"""NF-02: overhead of the sandbox on the reference training, versus a plain container.

Reference training: gradient boosting and random forest on 50,000 x 50 rows,
generated inside the runner with a fixed seed. Same image, same limits; only
the runtime differs. Ten repetitions each.
Usage: python3 nf02_overhead.py [--sandbox runsc] [--plain runc] [--reps 10]
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess

IMAGE = "papaia-data-runner:m0"
TRAINING = """
import time, numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
rng = np.random.default_rng(20261117)
x = rng.normal(size=(50000, 50)); y = (x[:, :5].sum(1) + rng.normal(size=50000) > 0).astype(int)
t = time.perf_counter()
HistGradientBoostingClassifier(max_iter=200, random_state=0).fit(x, y)
RandomForestClassifier(n_estimators=100, max_depth=12, n_jobs=4, random_state=0).fit(x, y)
print(round(time.perf_counter() - t, 3))
"""


def once(runtime: str) -> float:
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
        "--tmpfs",
        "/tmp:size=256m",
        "--cap-drop",
        "ALL",  # noqa: S108
        "--security-opt",
        "no-new-privileges",
        "--user",
        "65534:65534",
        "--cpus",
        "4",
        "--memory",
        "4g",
        IMAGE,
        "-c",
        TRAINING,
    ]
    return float(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sandbox", default="runsc")
    ap.add_argument("--plain", default="runc")
    ap.add_argument("--reps", type=int, default=10)
    a = ap.parse_args()
    res = {rt: [once(rt) for _ in range(a.reps)] for rt in dict.fromkeys([a.plain, a.sandbox])}
    med = {rt: statistics.median(v) for rt, v in res.items()}
    overhead = med[a.sandbox] / med[a.plain] - 1 if a.sandbox != a.plain else None
    print(
        json.dumps(
            {
                "runs_s": res,
                "median_s": med,
                "overhead": None if overhead is None else round(overhead, 3),
                "threshold": 0.30,
                "status": "measured"
                if a.sandbox.startswith("runsc") and a.sandbox != a.plain
                else "vorbereitet, nicht gemessen",
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
