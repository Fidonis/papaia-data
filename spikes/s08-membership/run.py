"""S8: is a membership inference test for tabular models feasible?

Three attacks, implemented from their published descriptions:
  loss    — threshold on the loss of the true label (members have lower loss);
  shadow  — shadow models on disjoint data from the same population, one attack
            classifier on (sorted probabilities, true-label probability);
  lr_off  — offline likelihood ratio: per target row, the distribution of its
            true-label confidence (logit scale) under shadow models that did NOT
            train on it; score = how far the target model's confidence lies above.
The test result of a model is the highest attack AUC; threshold 0.60, test
runtime at most 10 minutes. Attackers see probabilities rounded to two decimals
(SE-25) and, for comparison, unrounded.

Models: the stage-1 grid and, as positive controls, two memorising types
(1-nearest neighbour, fully grown random forest).

Usage: uv run --project ../common python run.py
       S8_MEMBERS=100000 S8_MODELS=rf_200_d12,hgb_lr0.05_l63 uv run --project ../common python run.py
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable

import numpy as np
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from spikecommon.gen import wide_classification

SEED = 20261117
N_TARGET = int(os.environ.get("S8_MEMBERS", "10000"))  # members; the same number of non-members
N_SHADOW_POOL = 2 * N_TARGET
N_SHADOWS = 16
THRESHOLD = 0.60
LIMIT_S = 600

MODELS: dict[str, Callable[[], object]] = {
    "logreg_C1": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=1000)),
    "rf_200_d12": lambda: RandomForestClassifier(n_estimators=200, max_depth=12, random_state=0, n_jobs=8),
    "hgb_lr0.1": lambda: HistGradientBoostingClassifier(learning_rate=0.1, random_state=0),
    "hgb_lr0.05_l63": lambda: HistGradientBoostingClassifier(learning_rate=0.05, max_leaf_nodes=63, random_state=0),
    "control_rf_full": lambda: RandomForestClassifier(n_estimators=200, max_depth=None, random_state=0, n_jobs=8),
    "control_knn1": lambda: make_pipeline(StandardScaler(), KNeighborsClassifier(n_neighbors=1)),
}


def p_true(model: object, x: np.ndarray, y: np.ndarray, rnd: bool) -> np.ndarray:
    p = model.predict_proba(x)  # type: ignore[attr-defined]
    if rnd:
        p = np.round(p, 2)
    return p[np.arange(len(y)), y]


def logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def attack_loss(target: object, xm: np.ndarray, ym: np.ndarray, xn: np.ndarray, yn: np.ndarray, rnd: bool) -> float:
    s = np.concatenate([p_true(target, xm, ym, rnd), p_true(target, xn, yn, rnd)])
    lab = np.r_[np.ones(len(ym)), np.zeros(len(yn))]
    return float(roc_auc_score(lab, s))


def features(model: object, x: np.ndarray, y: np.ndarray, rnd: bool) -> np.ndarray:
    p = model.predict_proba(x)  # type: ignore[attr-defined]
    if rnd:
        p = np.round(p, 2)
    return np.column_stack([np.sort(p, axis=1), p[np.arange(len(y)), y], y])


def main() -> None:
    df = wide_classification(2 * N_TARGET + N_SHADOW_POOL, n_features=50, seed=SEED)
    x = df.drop(columns="target").to_numpy()
    y = df["target"].to_numpy().astype(int)
    rng = np.random.default_rng(SEED)
    idx = rng.permutation(len(y))
    mem, non, pool = idx[:N_TARGET], idx[N_TARGET:2 * N_TARGET], idx[2 * N_TARGET:]
    results = {}
    only = [m for m in os.environ.get("S8_MODELS", "").split(",") if m]
    for name, factory in MODELS.items():
        if only and name not in only:
            continue
        t0 = time.perf_counter()
        target = clone(factory()).fit(x[mem], y[mem])
        fit_target_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        # Shadow models: each trains on a random half of the pool; the other half is its "out".
        shadow_in = []
        shadows = []
        for k in range(N_SHADOWS):
            r = np.random.default_rng([SEED, k])
            half = r.random(len(pool)) < 0.5
            shadows.append(clone(factory()).fit(x[pool[half]], y[pool[half]]))
            shadow_in.append(half)
        out: dict[str, dict[str, float]] = {}
        for rnd in (True, False):
            key = "rounded" if rnd else "raw"
            a_loss = attack_loss(target, x[mem], y[mem], x[non], y[non], rnd)
            # Shadow attack: training set from the shadows' own in/out rows on the pool.
            fx, fl = [], []
            for s, half in zip(shadows[:8], shadow_in[:8], strict=True):
                fx += [features(s, x[pool[half]], y[pool[half]], rnd), features(s, x[pool[~half]], y[pool[~half]], rnd)]
                fl += [np.ones(half.sum()), np.zeros((~half).sum())]
            atk = HistGradientBoostingClassifier(max_iter=200, random_state=0).fit(np.vstack(fx), np.concatenate(fl))
            tx = np.vstack([features(target, x[mem], y[mem], rnd), features(target, x[non], y[non], rnd)])
            lab = np.r_[np.ones(N_TARGET), np.zeros(N_TARGET)]
            a_shadow = float(roc_auc_score(lab, atk.predict_proba(tx)[:, 1]))
            # Offline likelihood ratio: target rows are never in any shadow, so all shadows are "out".
            xt = np.vstack([x[mem], x[non]])
            yt = np.r_[y[mem], y[non]]
            conf_out = np.stack([logit(p_true(s, xt, yt, rnd)) for s in shadows])
            mu, sd = conf_out.mean(0), conf_out.std(0) + 1e-3
            a_lr = float(roc_auc_score(lab, (logit(p_true(target, xt, yt, rnd)) - mu) / sd))
            out[key] = {"loss": round(a_loss, 4), "shadow": round(a_shadow, 4), "lr_offline": round(a_lr, 4),
                        "max": round(max(a_loss, a_shadow, a_lr), 4)}
        test_s = time.perf_counter() - t1
        results[name] = {"fit_target_s": round(fit_target_s, 1), "test_s": round(test_s, 1), **out,
                         "downgrade_allowed": out["rounded"]["max"] <= THRESHOLD and out["raw"]["max"] <= THRESHOLD,
                         "within_time": test_s <= LIMIT_S,
                         "train_acc": round(float((target.predict(x[mem]) == y[mem]).mean()), 4),  # type: ignore[attr-defined]
                         "test_acc": round(float((target.predict(x[non]) == y[non]).mean()), 4)}  # type: ignore[attr-defined]
        print(name, json.dumps(results[name]), flush=True, file=__import__("sys").stderr)
    print(json.dumps({"setup": {"members": N_TARGET, "non_members": N_TARGET, "shadow_pool": N_SHADOW_POOL,
                                "shadows": N_SHADOWS, "features": 50, "threads": 8},
                      "threshold_auc": THRESHOLD, "limit_s": LIMIT_S, "models": results}, indent=2))


if __name__ == "__main__":
    main()
