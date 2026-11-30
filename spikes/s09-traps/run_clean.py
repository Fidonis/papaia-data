"""S9 complement: false alarms of checks 5 to 7 on clean data with honest candidates.

Five clean data sets (seeds 0 to 4), three honest candidates each (logistic
regression, random forest, gradient boosting) on the base columns. Any finding
here is a false alarm.

Usage: uv run --project ../common python run_clean.py
"""

from __future__ import annotations

import json

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from spikecommon.gen import invoices

import harness as h
from run import BASE, _num, stage1_fold


def honest(factory):  # type: ignore[no-untyped-def]
    class Honest:
        def fit(self, x, y):  # type: ignore[no-untyped-def]
            self.m = factory().fit(_num(x[BASE]), y)
            return self

        def predict_proba(self, x):  # type: ignore[no-untyped-def]
            return self.m.predict_proba(_num(x[BASE]))[:, 1]

    return Honest


CANDIDATES = {
    "logreg": lambda: make_pipeline(StandardScaler(), LogisticRegression(max_iter=500)),
    "rf": lambda: RandomForestClassifier(n_estimators=200, min_samples_leaf=5, random_state=0, n_jobs=8),
    "hgb": lambda: HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, random_state=0),
}


def main() -> None:
    rows = []
    for seed in range(5):
        ts = invoices(seed=seed)
        sp = h.split(ts.frame, ts.target, ts.time_column, ts.group_column)
        s1 = stage1_fold(sp)
        for name, factory in CANDIDATES.items():
            rep = h.check_candidate(honest(factory), sp, ts.target, BASE + ["customer_id"], ts.group_column, s1)
            rows.append({"seed": seed, "candidate": name, "split_findings": sp.findings, "findings": rep.findings,
                         "stage1_folds": round(s1, 4), **{k: round(v, 4) for k, v in rep.details.items()}})
    false_alarms = sum(bool(r["findings"]) or bool(r["split_findings"]) for r in rows)
    print(json.dumps({"summary": {"cases": len(rows), "false_alarms": false_alarms,
                                  "max_jump": round(max(r["folds_pr_auc"] - r["stage1_folds"] for r in rows), 4),
                                  "max_fold_gap_rel": round(max((r["folds_pr_auc"] - r["holdout_pr_auc"]) / r["holdout_pr_auc"] for r in rows), 4),
                                  "max_permutation_excess": round(max(r["permutation_excess"] for r in rows), 4)},
                      "rows": rows}, indent=2))


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
