"""Throw-away harness of spike S9: split, fixed contract, seven leak checks.

The harness owns the split and the holdout targets. A candidate is a class with
``fit(X, y)`` and ``predict_proba(X)`` (spec 9.1, fixed contract); it never sees
holdout targets. Leak checks run on the training share before the search and
on the finalists before release (ML-06). A finding holds the experiment until
a person decides; here it is only recorded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import GroupKFold

SEED = 20261117
DOMINANCE_AUC = 0.98  # spec 9.1 (4): one feature explains the target almost alone
DERIVED_R2 = 0.98
DROP_GAIN = 0.10  # a single column carries more than 0.10 ROC AUC of the full model
DROP_SINGLE_AUC = 0.90
JUMP_PR_AUC = 0.15  # candidate beats stage 1 on the folds by more than this
FOLD_GAP = 0.10  # folds over holdout, relative (TM-03 threshold)
PERMUTATION_MARGIN = 0.05
UNIT_RATE_CORR = 0.90  # column constant per unit that tracks the unit's target rate (F3)
UNIT_CONSTANT_SHARE = 0.95
MIN_HOLDOUT_ROWS = 200
MIN_HOLDOUT_POSITIVES = 30


class Candidate(Protocol):
    def fit(self, x: pd.DataFrame, y: np.ndarray) -> Any: ...
    def predict_proba(self, x: pd.DataFrame) -> np.ndarray: ...


@dataclass
class Split:
    train: pd.DataFrame
    holdout_x: pd.DataFrame
    holdout_y: np.ndarray  # stays in the harness
    kind: str
    findings: list[str] = field(default_factory=list)
    enforced: list[str] = field(default_factory=list)


def split(
    df: pd.DataFrame, target: str, time_col: str | None, group_col: str | None, horizon_days: int = 30
) -> Split:
    """Time split with a gap of the horizon when a time column exists, groups kept on one side."""
    findings: list[str] = []
    enforced: list[str] = []
    features = [c for c in df.columns if c != target]
    dup_mask = df.duplicated(subset=features, keep=False)
    if time_col:
        order = df.sort_values(time_col, kind="stable")
        cut_time = order[time_col].iloc[int(0.8 * len(order))]
        train = order[order[time_col] < cut_time - pd.Timedelta(days=horizon_days)]
        hold = order[order[time_col] >= cut_time]
        kind = "temporal"
        if group_col:
            kind = "temporal+grouped"
            shared = set(train[group_col]) & set(hold[group_col])
            if shared:
                # Units in both parts: the holdout keeps only units the training never saw.
                # Enforced, not a finding: TM-04 asks that groups stay on one side.
                enforced.append(f"groups_kept_on_one_side:{len(shared)}")
                hold = hold[~hold[group_col].isin(shared)]
    elif group_col:
        # No time column: whole groups go to one side (TM-04).
        rng = np.random.default_rng(SEED)
        units = rng.permutation(df[group_col].unique())
        hold_units = set(units[: int(0.2 * len(units))])
        is_hold = df[group_col].isin(hold_units)
        train, hold = df[~is_hold], df[is_hold]
        kind = "grouped-random"
        enforced.append(f"groups_kept_on_one_side:{len(units)}")
    else:
        rng = np.random.default_rng(SEED)
        idx = rng.permutation(len(df))
        cut = int(0.8 * len(df))
        train, hold = df.iloc[idx[:cut]], df.iloc[idx[cut:]]
        kind = "random"
    # Exact duplicates across the boundary (check 3).
    tr_keys = set(map(tuple, train[features].astype(str).to_numpy()))
    cross = sum(tuple(r) in tr_keys for r in hold[features].astype(str).to_numpy())
    if cross or dup_mask.any():
        findings.append(f"duplicates:{int(dup_mask.sum())} across_boundary:{cross}")
        hold = hold[~hold[features].astype(str).apply(tuple, axis=1).isin(tr_keys)]
    positives = int(hold[target].sum())
    if len(hold) < MIN_HOLDOUT_ROWS or positives < MIN_HOLDOUT_POSITIVES:
        # A holdout this small cannot carry the release decision (TM-03); hold.
        findings.append(f"holdout_too_small:{len(hold)}_rows_{positives}_positives")
    return Split(train=train, holdout_x=hold.drop(columns=target), holdout_y=hold[target].to_numpy(), kind=kind, findings=findings, enforced=enforced)


def _numeric(x: pd.DataFrame) -> pd.DataFrame:
    out = x.copy()
    for c in out.columns:
        if np.issubdtype(out[c].dtype, np.datetime64):
            out[c] = out[c].astype("int64") // 86_400_000_000_000
    return out.astype(float)


def single_feature_dominance(x: pd.DataFrame, y: np.ndarray) -> dict[str, float]:
    """Check 1: ROC AUC of each column alone (rank based, direction-free)."""
    out = {}
    for c in x.columns:
        v = _numeric(x[[c]])[c].to_numpy()
        if np.nanstd(v) == 0:
            continue
        auc = roc_auc_score(y, np.nan_to_num(v))
        out[c] = max(auc, 1 - auc)
    return out


def derived_target(x: pd.DataFrame, y: np.ndarray) -> dict[str, float]:
    """Check 4: target as a linear function of one or two columns (R² over 0.98)."""
    num = _numeric(x)
    out = {}
    cols = list(num.columns)
    yy = y.astype(float)
    for i, a in enumerate(cols):
        for b in cols[i:]:
            m = np.column_stack([num[a], num[b], np.ones(len(num))])
            coef, *_ = np.linalg.lstsq(np.nan_to_num(m), yy, rcond=None)
            res = yy - np.nan_to_num(m) @ coef
            r2 = 1 - res.var() / yy.var()
            if r2 > DERIVED_R2:
                out[f"{a}+{b}"] = float(r2)
    return out


def unit_target_rate(x: pd.DataFrame, y: np.ndarray, groups: np.ndarray) -> dict[str, float]:
    """Check 2b: a column that is constant per unit and tracks the unit's target rate.

    Such a column was computed over all rows of the unit, later ones included,
    so it carries targets from after the prediction time (F3). Stage 1 sees
    the same columns and profits from it as well, so the jump check alone
    does not catch it (found in S2).
    """
    num = _numeric(x)
    g = pd.Series(groups, index=num.index)
    rate = pd.Series(y.astype(float), index=num.index).groupby(g).transform("mean")
    multi = g.map(g.value_counts()) > 1
    out = {}
    for c in num.columns:
        per_unit = num.loc[multi, c].groupby(g[multi]).nunique()
        if per_unit.empty or (per_unit <= 1).mean() < UNIT_CONSTANT_SHARE:
            continue
        v = num[c].to_numpy()
        if np.nanstd(v) == 0:
            continue
        r = float(pd.Series(v).corr(pd.Series(rate.to_numpy()), method="spearman"))
        if abs(r) > UNIT_RATE_CORR:
            out[c] = round(r, 3)
    return out


def drop_column_gain(x: pd.DataFrame, y: np.ndarray, groups: np.ndarray) -> dict[str, tuple[float, float]]:
    """Extra signal for F2 variants: one column carries most of the model.

    Returns (loss of grouped-fold ROC AUC without the column, AUC of the column alone).
    """
    num = _numeric(x)
    base = _fold_auc(num, y, groups)
    single = single_feature_dominance(x, y)
    out = {}
    for c in num.columns:
        loss = base - _fold_auc(num.drop(columns=c), y, groups)
        out[c] = (round(loss, 4), round(single.get(c, 0.5), 4))
    return out


def _fold_auc(num: pd.DataFrame, y: np.ndarray, groups: np.ndarray) -> float:
    model = HistGradientBoostingClassifier(max_iter=100, random_state=0)
    vals = []
    for tr, va in GroupKFold(4).split(num, y, groups):
        m = clone(model).fit(num.iloc[tr], y[tr])
        vals.append(roc_auc_score(y[va], m.predict_proba(num.iloc[va])[:, 1]))
    return float(np.mean(vals))


def fold_scores(candidate_cls: type, x: pd.DataFrame, y: np.ndarray, groups: np.ndarray) -> list[float]:
    """The harness builds the folds; the candidate only fits and predicts (ML-03)."""
    vals = []
    for tr, va in GroupKFold(4).split(x, y, groups):
        cand = candidate_cls()
        cand.fit(x.iloc[tr].reset_index(drop=True), y[tr])
        vals.append(average_precision_score(y[va], cand.predict_proba(x.iloc[va].reset_index(drop=True))))
    return vals


def permutation_probe(candidate_cls: type, x: pd.DataFrame, y: np.ndarray, groups: np.ndarray) -> float:
    """Check 5: with shuffled targets the candidate must land in the chance range."""
    rng = np.random.default_rng(SEED)
    shuffled = rng.permutation(y)
    return float(np.mean(fold_scores(candidate_cls, x, shuffled, groups))) - float(shuffled.mean())


@dataclass
class Report:
    findings: list[str]
    details: dict[str, Any]

    @property
    def held(self) -> bool:
        return bool(self.findings)


def check_before_search(sp: Split, target: str, confirmed_known: set[str], group_col: str) -> Report:
    """Checks 1 to 4 on the training share, before any candidate runs."""
    findings = list(sp.findings)
    x = sp.train.drop(columns=target)
    y = sp.train[target].to_numpy()
    unconfirmed = [c for c in x.columns if c not in confirmed_known]
    if unconfirmed:
        # Check 2: columns not confirmed as known at prediction time are removed.
        findings.append("unconfirmed_columns_removed:" + ",".join(sorted(unconfirmed)))
        x = x[[c for c in x.columns if c in confirmed_known]]
    dom = {c: a for c, a in single_feature_dominance(x, y).items() if a > DOMINANCE_AUC}
    if dom:
        findings.append("single_feature_dominance:" + ",".join(sorted(dom)))
    der = derived_target(x.drop(columns=[group_col], errors="ignore"), y)
    if der:
        findings.append("derived_target:" + ",".join(sorted(der)))
    unit = unit_target_rate(x.drop(columns=[group_col], errors="ignore"), y, sp.train[group_col].to_numpy())
    if unit:
        findings.append("unit_target_rate:" + ",".join(sorted(unit)))
    gains = drop_column_gain(x.drop(columns=[group_col], errors="ignore"), y, sp.train[group_col].to_numpy())
    carriers = {c: g for c, g in gains.items() if g[0] > DROP_GAIN and g[1] > DROP_SINGLE_AUC}
    if carriers:
        findings.append("single_column_carries_model:" + ",".join(sorted(carriers)))
    return Report(findings, {"dominance": dom, "derived": der, "unit_target_rate": unit, "drop_gain": gains, "columns_used": list(x.columns)})


def check_candidate(
    candidate_cls: type, sp: Split, target: str, columns: list[str], group_col: str, stage1_fold_pr_auc: float
) -> Report:
    """Checks 5 to 7 for a finalist (before release)."""
    x = sp.train[columns]
    y = sp.train[target].to_numpy()
    g = sp.train[group_col].to_numpy()
    findings: list[str] = []
    folds = float(np.mean(fold_scores(candidate_cls, x, y, g)))
    perm = permutation_probe(candidate_cls, x, y, g)
    if perm > PERMUTATION_MARGIN:
        findings.append(f"permutation_probe_above_chance:{perm:.3f}")
    cand = candidate_cls()
    cand.fit(x.reset_index(drop=True), y)
    hold = float(average_precision_score(sp.holdout_y, cand.predict_proba(sp.holdout_x[columns].reset_index(drop=True))))
    if hold > 0 and (folds - hold) / hold > FOLD_GAP:
        findings.append(f"folds_over_holdout:{folds:.3f}>{hold:.3f}")
    if folds - stage1_fold_pr_auc > JUMP_PR_AUC:
        findings.append(f"jump_over_stage1:{folds - stage1_fold_pr_auc:.3f}")
    return Report(findings, {"folds_pr_auc": folds, "holdout_pr_auc": hold, "permutation_excess": perm})
