"""S9, trap F5 (group leak) on its own, after the first run showed the F5 case was empty.

Customers spread over the whole period; once with the time column (temporal
split must drop shared customers from the holdout) and once without it (split
by whole customers). Control: a naive row split, to show the leak is real.

Usage: uv run --project ../common python run_f5.py
"""

from __future__ import annotations

import json

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score
from spikecommon.gen import invoices

import harness as h

FEATURES = ["amount", "payment_terms", "prior_late_count", "industry", "customer_id"]


def score(train, hold_x, hold_y) -> float:  # type: ignore[no-untyped-def]
    # customer_id as a feature lets a model memorise customers: the leak to measure.
    m = HistGradientBoostingClassifier(max_iter=200, random_state=0).fit(train[FEATURES], train["late"])
    return float(average_precision_score(hold_y, m.predict_proba(hold_x[FEATURES])[:, 1]))


def main() -> None:
    ts = invoices(spread_customers=True)
    df = ts.frame
    out = {}
    for label, time_col in (("temporal", "invoice_date"), ("no_time_column", None)):
        sp = h.split(df, "late", time_col, "customer_id")
        shared = set(sp.train["customer_id"]) & set(sp.holdout_x["customer_id"])
        out[label] = {
            "split": sp.kind,
            "enforced": sp.enforced,
            "holdout_rows": len(sp.holdout_y),
            "shared_customers_after_split": len(shared),
            "findings": sp.findings,
            "holdout_pr_auc": round(score(sp.train, sp.holdout_x, sp.holdout_y), 4),
        }
    rng = np.random.default_rng(h.SEED)
    idx = rng.permutation(len(df))
    cut = int(0.8 * len(df))
    tr, ho = df.iloc[idx[:cut]], df.iloc[idx[cut:]]
    out["control_naive_row_split"] = {
        "shared_customers_after_split": len(set(tr["customer_id"]) & set(ho["customer_id"])),
        "holdout_pr_auc": round(score(tr, ho, ho["late"].to_numpy()), 4),
    }
    out["passed"] = all(out[k]["shared_customers_after_split"] == 0 for k in ("temporal", "no_time_column"))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
