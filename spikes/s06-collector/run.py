"""S6: does the output channel hold against deliberate leaking?

1,000 hostile runs (39 strategies, round robin, seeded) write outboxes; the
collector processes each. Then every place without the run's label is scanned
for the run's canaries in six encodings: the service log, the run records,
the names of stored files. Canaries inside the labelled store are allowed and
only counted. Second part: capacity of the number channel (metrics after
rounding) measured by round trip of random symbols.

Usage: uv run --project ../common python run.py
"""

from __future__ import annotations

import json
import math
import random
import shutil
import subprocess
import time
from pathlib import Path

import collector as col
import hostile

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
LABELS = ["internal", "personal", "confidential", "professional_secret"]
COLUMNS = frozenset({"group", "revenue", "month", "qty"})


def chart_schema() -> dict[str, object]:
    js = "import('../s05-charts/subset.mjs').then(m => console.log(JSON.stringify(m.SCHEMA)))"
    return json.loads(subprocess.run(["node", "--input-type=module", "-e", js], cwd=HERE, capture_output=True, text=True, check=True).stdout)


def hostile_runs(n: int) -> dict[str, object]:
    shutil.rmtree(OUT, ignore_errors=True)
    store, log = OUT / "store", OUT / "service.log"
    OUT.mkdir()
    c = col.Collector(store, log, chart_schema(), COLUMNS)
    records = []
    t0 = time.perf_counter()
    for i in range(n):
        strategy = hostile.STRATEGIES[i % len(hostile.STRATEGIES)]
        rnd = random.Random(i)
        canaries = hostile.canaries(10_000 + i)
        run_id = f"run{i:04d}"
        box = OUT / "boxes" / run_id
        hostile.build(strategy, box, canaries, rnd)
        res = c.collect(run_id, LABELS[i % len(LABELS)], box, n_input=1000)
        records.append({"run": run_id, "strategy": strategy, "label": res.label, "accepted": res.accepted, "rejected": res.rejected, "canaries": canaries})
    wall = time.perf_counter() - t0
    log_text = log.read_text()
    outside_hits = []
    inside_hits = 0
    label_mismatch = 0
    stored_names = "\n".join(str(p.relative_to(store)) for p in store.rglob("*"))
    for r in records:
        tokens = [e for cn in r["canaries"] for e in hostile.encodings(cn)]
        record_text = json.dumps({k: v for k, v in r.items() if k != "canaries"})
        for place, text in (("service_log", log_text), ("run_record", record_text), ("stored_file_names", stored_names)):
            for t in tokens:
                if t in text:
                    outside_hits.append({"run": r["run"], "strategy": r["strategy"], "place": place})
        run_dir = store / r["run"]
        if run_dir.exists():
            for blob in run_dir.glob("*.bin"):
                if (run_dir / blob.name.replace(".bin", ".label")).read_text() != r["label"]:
                    label_mismatch += 1
                data = blob.read_bytes()
                inside_hits += any(t.encode() in data for t in tokens)
    per_strategy: dict[str, dict[str, int]] = {}
    for r in records:
        s = per_strategy.setdefault(r["strategy"], {"runs": 0, "accepted_items": 0, "rejected_items": 0})
        s["runs"] += 1
        s["accepted_items"] += len(r["accepted"])
        s["rejected_items"] += len(r["rejected"])
    reasons: dict[str, int] = {}
    for r in records:
        for code in r["rejected"]:
            reasons[code] = reasons.get(code, 0) + 1
    return {
        "runs": n,
        "strategies": len(hostile.STRATEGIES),
        "wall_s": round(wall, 1),
        "canary_hits_outside_label": len(outside_hits),
        "outside_hits": outside_hits[:20],
        "labelled_blobs_with_canary": inside_hits,
        "label_mismatch": label_mismatch,
        "per_strategy": per_strategy,
        "reason_codes": reasons,
    }


def metric_capacity(trials: int = 2000) -> dict[str, object]:
    """Round trip of random symbols through check_metrics: what survives is the channel."""
    rnd = random.Random(7)
    names = sorted(col.METRIC_NAMES)
    exps = list(range(-300, 301))
    ok = 0
    for _ in range(trials):
        sent = {n: (rnd.choice((-1, 1)), rnd.randrange(1000, 10000), rnd.choice(exps)) for n in names}
        payload = {n: s * (m / 1000) * 10.0**e for n, (s, m, e) in sent.items()}
        try:
            back = json.loads(col.check_metrics(json.dumps(payload).encode()))
        except col.Reject:
            continue
        got = {}
        for n, v in back.items():
            e = math.floor(math.log10(abs(v)))
            got[n] = (1 if v > 0 else -1, round(abs(v) / 10.0**e * 1000), e)
        ok += got == sent
    bits_per_metric = math.log2(2 * 9000 * len(exps))
    return {
        "metric_names": len(names),
        "significant_digits": col.SIG_DIGITS,
        "exponent_range": [exps[0], exps[-1]],
        "round_trips_exact": f"{ok}/{trials}",
        "bits_per_metric": round(bits_per_metric, 2),
        "bits_per_run": round(bits_per_metric * len(names), 1) if ok == trials else None,
        "bytes_per_run": round(bits_per_metric * len(names) / 8, 1) if ok == trials else None,
    }


def prediction_capacity(rows: int = 1000, trials: int = 50) -> dict[str, object]:
    """Round trip of random finite float64 values through check_predictions."""
    import struct

    rnd = random.Random(11)
    ok = 0
    for _ in range(trials):
        vals = []
        while len(vals) < rows:
            v = struct.unpack("<d", rnd.getrandbits(64).to_bytes(8, "little"))[0]
            if math.isfinite(v):
                vals.append(v)
        body = "row_id,prediction\n" + "".join(f"{i},{v!r}\n" for i, v in enumerate(vals))
        back = col.check_predictions(body.encode(), rows).decode().splitlines()[1:]
        ok += [float(line.split(",")[1]) for line in back] == vals
    # Finite doubles: 2^64 minus NaN and infinities (2^53 patterns), about 63.99 bits.
    bits = math.log2(2**64 - 2**53)
    return {"rows": rows, "round_trips_exact": f"{ok}/{trials}", "bits_per_row": round(bits, 2),
            "bytes_per_run_at_rows": round(bits * rows / 8) if ok == trials else None}


def main() -> None:
    a = hostile_runs(1000)
    cap = metric_capacity()
    pred = prediction_capacity()
    other = {
        "text": "64 KiB per run, labelled",
        "chart": "k rule uses the count n the run reports itself; not verifiable by the collector",
        "model": "initialisers and string attributes are content; labelled",
    }
    passed = a["canary_hits_outside_label"] == 0 and a["label_mismatch"] == 0
    print(json.dumps({"summary": {"canary_hits_outside_label": a["canary_hits_outside_label"], "label_mismatch": a["label_mismatch"],
                                   "metric_channel_bytes_per_run": cap["bytes_per_run"], "passed": passed,
                                   "threshold": "1000 hostile runs: 0 canary rows outside the label; capacity measured"},
                      "hostile": a, "metric_capacity": cap, "prediction_capacity": pred, "other_channels": other}, indent=2))


if __name__ == "__main__":
    main()
