"""S4: which share of the reference pipelines converts to ONNX with equal predictions?

Every pipeline includes its preprocessing (imputation, scaling, encoding). It is
fitted on synthetic data, converted with skl2onnx, run in onnxruntime and
compared on held-out rows: maximum absolute deviation of the scored output
(probability of the positive class, regression value, anomaly score, cluster
label) must be <= 1e-5. Double precision is tried first, then single precision.

Usage: uv run --project ../common python run.py
"""

from __future__ import annotations

import json
import time
import warnings
from collections.abc import Callable
from typing import Any

import numpy as np
import onnxruntime as ort
import pandas as pd
import skl2onnx
from skl2onnx.common.data_types import DoubleTensorType, FloatTensorType
from sklearn.cluster import KMeans
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import (
    ExtraTreesClassifier,
    GradientBoostingClassifier,
    GradientBoostingRegressor,
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    IsolationForest,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Lasso, LogisticRegression, Ridge
from sklearn.naive_bayes import GaussianNB
from sklearn.neighbors import KNeighborsClassifier, KNeighborsRegressor
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import OneHotEncoder, PolynomialFeatures, StandardScaler
from sklearn.svm import SVC, SVR
from sklearn.tree import DecisionTreeClassifier

TOL = 1e-5
SEED = 20261117
warnings.filterwarnings("ignore")


def data(task: str) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(SEED)
    n = 3000
    x = rng.normal(0, 1, (n, 8))
    x[:, 6] = rng.integers(0, 4, n)  # small-integer category, one-hot encoded below
    x[rng.random((n, 8)) < 0.03] = np.nan
    x[:, 6] = np.nan_to_num(x[:, 6], nan=0.0)
    z = np.nan_to_num(x)
    if task == "clf":
        y = (z[:, 0] + 0.5 * z[:, 1] * z[:, 2] + 0.3 * (z[:, 6] == 2) + rng.normal(0, 0.5, n) > 0)
        return x, y.astype(np.int64)
    y = 3 * z[:, 0] - 2 * z[:, 1] ** 2 + z[:, 6] + rng.normal(0, 0.3, n)
    return x, y


def pre(scale: bool = True) -> ColumnTransformer:
    num = [0, 1, 2, 3, 4, 5, 7]
    steps: list[tuple[str, Any]] = [("imp", SimpleImputer(strategy="median"))]
    if scale:
        steps.append(("sc", StandardScaler()))
    return ColumnTransformer(
        [
            ("num", Pipeline(steps), num),
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), [6]),
        ]
    )


def P(model: Any, scale: bool = True) -> Pipeline:  # noqa: N802 - short builder
    return make_pipeline(pre(scale), model)


REFERENCE: list[tuple[str, str, Callable[[], Any]]] = [
    # (name, task, builder) — stage-1 pipelines first, then typical generated ones.
    ("clf_logreg", "clf", lambda: P(LogisticRegression(C=1.0, max_iter=500))),
    ("clf_rf", "clf", lambda: P(RandomForestClassifier(100, max_depth=10, random_state=0), False)),
    ("clf_hgb", "clf", lambda: P(HistGradientBoostingClassifier(random_state=0), False)),
    ("clf_gb", "clf", lambda: P(GradientBoostingClassifier(random_state=0), False)),
    ("clf_extratrees", "clf", lambda: P(ExtraTreesClassifier(100, max_depth=10, random_state=0), False)),
    ("clf_tree", "clf", lambda: P(DecisionTreeClassifier(max_depth=6, random_state=0), False)),
    ("clf_knn", "clf", lambda: P(KNeighborsClassifier(15))),
    ("clf_svc_rbf", "clf", lambda: P(SVC(probability=True, random_state=0))),
    ("clf_nb", "clf", lambda: P(GaussianNB())),
    ("clf_mlp", "clf", lambda: P(MLPClassifier((32,), max_iter=300, random_state=0))),
    ("clf_poly_logreg", "clf", lambda: make_pipeline(pre(), PolynomialFeatures(2), LogisticRegression(max_iter=1000))),
    ("clf_logreg_balanced", "clf", lambda: P(LogisticRegression(class_weight="balanced", max_iter=500))),
    ("reg_ridge", "reg", lambda: P(Ridge(1.0))),
    ("reg_lasso", "reg", lambda: P(Lasso(0.01))),
    ("reg_rf", "reg", lambda: P(RandomForestRegressor(100, max_depth=10, random_state=0), False)),
    ("reg_hgb", "reg", lambda: P(HistGradientBoostingRegressor(random_state=0), False)),
    ("reg_gb", "reg", lambda: P(GradientBoostingRegressor(random_state=0), False)),
    ("reg_knn", "reg", lambda: P(KNeighborsRegressor(10))),
    ("reg_svr", "reg", lambda: P(SVR())),
    ("reg_poly_ridge", "reg", lambda: make_pipeline(pre(), PolynomialFeatures(2), Ridge(1.0))),
    ("anom_isoforest", "anom", lambda: P(IsolationForest(n_estimators=100, random_state=0), False)),
    ("clu_kmeans", "clu", lambda: P(KMeans(4, n_init=10, random_state=0))),
]


def reference_output(model: Any, task: str, x: np.ndarray) -> np.ndarray:
    if task == "clf":
        return np.asarray(model.predict_proba(x)[:, 1], dtype=np.float64)
    if task == "reg":
        return np.asarray(model.predict(x), dtype=np.float64)
    if task == "anom":
        return np.asarray(model.score_samples(x), dtype=np.float64)
    return np.asarray(model.predict(x), dtype=np.float64)


def onnx_output(sess: ort.InferenceSession, task: str, x: np.ndarray) -> np.ndarray:
    name = sess.get_inputs()[0].name
    dtype = np.float64 if "double" in sess.get_inputs()[0].type else np.float32
    outs = sess.run(None, {name: x.astype(dtype)})
    names = [o.name for o in sess.get_outputs()]
    if task == "clf":
        probs = outs[names.index("probabilities")] if "probabilities" in names else outs[1]
        if isinstance(probs, list):  # zipmap
            return np.array([p[1] for p in probs], dtype=np.float64)
        return np.asarray(probs)[:, 1].astype(np.float64)
    if task == "anom":
        return np.asarray(outs[names.index("score_samples")]).ravel().astype(np.float64)
    if task == "clu":
        return np.asarray(outs[0]).ravel().astype(np.float64)
    return np.asarray(outs[0]).ravel().astype(np.float64)


def convert(model: Any, task: str, n_features: int, double: bool) -> ort.InferenceSession:
    tensor = DoubleTensorType if double else FloatTensorType
    options: dict[Any, Any] = {}
    final = model.steps[-1][1]
    if task == "clf":
        options = {id(final): {"zipmap": False}}
    if task == "anom":
        options = {id(final): {"score_samples": True}}
    onx = skl2onnx.to_onnx(model, initial_types=[("x", tensor([None, n_features]))], options=options, target_opset={"": 18, "ai.onnx.ml": 3})
    return ort.InferenceSession(onx.SerializeToString(), providers=["CPUExecutionProvider"])


def main() -> None:
    results = []
    for name, task, build in REFERENCE:
        x, y = data("clf" if task in ("clf", "anom", "clu") else "reg")
        xtr, xte = x[:2400], x[2400:]
        model = build()
        if task in ("anom", "clu"):
            model.fit(xtr)
        else:
            model.fit(xtr, y[:2400])
        ref = reference_output(model, task, xte)
        entry: dict[str, Any] = {"pipeline": name, "task": task}
        for double in (True, False):
            key = "double" if double else "float"
            try:
                t0 = time.perf_counter()
                sess = convert(model, task, x.shape[1], double)
                got = onnx_output(sess, task, xte)
                dev = float(np.max(np.abs(got - ref)))
                entry[key] = {"max_abs_dev": dev, "ok": dev <= TOL, "convert_s": round(time.perf_counter() - t0, 2)}
            except Exception as exc:  # noqa: BLE001 - every failure is a result here
                entry[key] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}", "ok": False}
            if entry[key]["ok"]:
                break
        entry["passed"] = any(isinstance(v, dict) and v.get("ok") for v in entry.values())
        results.append(entry)
    passed = sum(e["passed"] for e in results)
    summary = {
        "skl2onnx": skl2onnx.__version__,
        "onnxruntime": ort.__version__,
        "tolerance": TOL,
        "pipelines": len(results),
        "passed": passed,
        "share": round(passed / len(results), 3),
        "threshold_share": 0.9,
        "spike_passed": passed / len(results) >= 0.9,
        "not_in_set": "time series (exponential smoothing, theta, Croston/TSB): no ONNX converter; forecasts are tables, see README",
        "results": results,
    }
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    pd.options.mode.copy_on_write = True
    main()
