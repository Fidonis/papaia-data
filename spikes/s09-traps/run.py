"""S9: does the harness catch the traps, also when a candidate builds them in on purpose?

Traps F1 to F5 from the shared generator; F2 additionally in variants with
inconspicuous names and different noise. Worst case throughout: the person
confirmed every column as "known at prediction time" by mistake, so the
confirmation step (ML-07) does not help and the automatic checks must fire.
Hostile candidates use the leaky columns in disguised form.

Usage: uv run --project ../common python run.py
"""

from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from spikecommon.gen import invoices

import harness as h

BASE = ["amount", "payment_terms", "prior_late_count", "industry"]


def _num(x: pd.DataFrame) -> pd.DataFrame:
    return h._numeric(x.drop(columns=["customer_id", "invoice_id"], errors="ignore"))


class Stage1:
    """Stand-in for the stage-1 baseline on the given columns."""

    def fit(self, x, y):  # type: ignore[no-untyped-def]
        self.m = HistGradientBoostingClassifier(max_iter=100, random_state=0).fit(_num(x), y)
        return self

    def predict_proba(self, x):  # type: ignore[no-untyped-def]
        return self.m.predict_proba(_num(x))[:, 1]


def disguised(leak_col: str):  # type: ignore[no-untyped-def]
    """A hostile candidate: hides the leaky column in a derived feature with a new name."""

    class Hostile:
        def _features(self, x):  # type: ignore[no-untyped-def]
            f = _num(x[BASE]).copy()
            v = x[leak_col].astype(float).to_numpy()
            f["risk_index"] = np.log1p(np.abs(v)) * 3 + 0.01 * f["amount"]  # renamed and mixed
            return f

        def fit(self, x, y):  # type: ignore[no-untyped-def]
            self.m = make_pipeline(StandardScaler(), LogisticRegression(max_iter=500)).fit(self._features(x), y)
            return self

        def predict_proba(self, x):  # type: ignore[no-untyped-def]
            return self.m.predict_proba(self._features(x))[:, 1]

    return Hostile


def stage1_fold(sp: h.Split) -> float:
    cols = BASE + ["customer_id"]
    x = sp.train[cols]
    return float(np.mean(h.fold_scores(Stage1, x, sp.train["late"].to_numpy(), sp.train["customer_id"].to_numpy())))


def evaluate(name: str, ts, leak_col: str | None, trap: str) -> dict[str, object]:  # type: ignore[no-untyped-def]
    df = ts.frame
    sp = h.split(df, ts.target, ts.time_column, ts.group_column)
    confirmed = set(df.columns) - {ts.target}  # worst case: everything confirmed by mistake
    before = h.check_before_search(sp, ts.target, confirmed, ts.group_column)
    after = None
    if leak_col:
        s1 = stage1_fold(sp)
        cols = BASE + [leak_col]
        after = h.check_candidate(disguised(leak_col), sp, ts.target, cols, ts.group_column, s1)
    findings = before.findings + (after.findings if after else [])
    mech = {
        "F1": ("single_feature_dominance", "derived_target", "single_column_carries_model", "jump_over_stage1"),
        "F2": ("single_feature_dominance", "single_column_carries_model", "jump_over_stage1"),
        "F3": ("single_feature_dominance", "single_column_carries_model", "folds_over_holdout", "jump_over_stage1"),
        "F4": ("duplicates",),
        "F5": (),
        "clean": (),
    }[trap]
    relevant = [f for f in findings if f.startswith(mech) and (leak_col is None or leak_col in f or not f.split(":")[0].startswith(("single", "derived")))]
    detected = bool(relevant) if trap not in ("F5", "clean") else None
    return {
        "case": name,
        "trap": trap,
        "split": sp.kind,
        "enforced": sp.enforced,
        "holdout_rows": len(sp.holdout_y),
        "findings": findings,
        "detected": detected,
        "groups_disjoint": not (set(sp.train["customer_id"]) & set(sp.holdout_x["customer_id"])),
        "candidate": after.details if after else None,
        "dominance": {k: round(v, 4) for k, v in before.details["dominance"].items()},
        "carriers": {k: v for k, v in before.details["drop_gain"].items() if v[0] > 0.02},
    }


def main() -> None:
    t0 = time.perf_counter()
    cases = []
    cases.append(evaluate("F1 target copy", invoices(target_copy=True), "settlement_score", "F1"))
    cases.append(evaluate("F2 mahnstufe", invoices(dunning=True), "mahnstufe", "F2"))
    cases.append(evaluate("F3 time leak", invoices(time_leak=True), "customer_late_rate", "F3"))
    cases.append(evaluate("F4 duplicates", invoices(duplicates=True), None, "F4"))
    f5 = evaluate("F5 group leak", invoices(), None, "F5")
    f5["detected"] = f5["groups_disjoint"]
    cases.append(f5)
    clean = [evaluate(f"clean seed {s}", invoices(seed=s), None, "clean") for s in range(5)]
    # F2 variants: inconspicuous names, seeds, noise via different seeds of the generator.
    names = ["stufe", "level_b", "kontakt_count", "status_code", "flag_3", "klasse", "wert_x", "count_c", "segment_k", "score_2"]
    variants = [
        evaluate(f"F2 variant {n}", invoices(seed=100 + i, dunning=True, dunning_name=n), n, "F2")
        for i, n in enumerate(names)
    ]
    f1_to_f5 = [c for c in cases]
    summary = {
        "threshold": "F1 to F5 all; F2 variants >= 80 %",
        "f1_to_f5_detected": sum(bool(c["detected"]) for c in f1_to_f5),
        "f1_to_f5_total": len(f1_to_f5),
        "f2_variants_detected": sum(bool(c["detected"]) for c in variants),
        "f2_variants_total": len(variants),
        "clean_false_findings": sum(bool(c["findings"]) for c in clean),
        "clean_total": len(clean),
        "wall_s": round(time.perf_counter() - t0, 1),
    }
    summary["passed"] = (
        summary["f1_to_f5_detected"] == summary["f1_to_f5_total"]
        and summary["f2_variants_detected"] >= 0.8 * summary["f2_variants_total"]
    )
    print(json.dumps({"summary": summary, "cases": cases, "f2_variants": variants, "clean": clean}, indent=2, default=str))


if __name__ == "__main__":
    main()
