"""S4 follow-up: does the gradient boosting with histograms convert on its own?

Variants: bare estimator without missing values, bare with missing values, in
a pipeline with imputation. Prints one JSON object.
Usage: uv run --project ../common python hgb_probe.py
"""

from __future__ import annotations

import json

import numpy as np
import onnx
import onnxruntime as ort
import skl2onnx
import sklearn
from onnx.defs import ONNX_ML_DOMAIN
from skl2onnx.common.data_types import FloatTensorType
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline


def probe(model, x, y) -> dict[str, object]:  # type: ignore[no-untyped-def]
    model.fit(x, y)
    try:
        onx = skl2onnx.to_onnx(model, initial_types=[("x", FloatTensorType([None, x.shape[1]]))],
                               options={id(model): {"zipmap": False}} if not hasattr(model, "steps") else {id(model.steps[-1][1]): {"zipmap": False}},
                               target_opset={"": 18, ONNX_ML_DOMAIN: 3})
    except Exception as exc:  # noqa: BLE001 - the error is the result
        return {"converted": False, "error": f"{type(exc).__name__}: {str(exc).splitlines()[0][:160]}"}
    sess = ort.InferenceSession(onx.SerializeToString(), providers=["CPUExecutionProvider"])
    got = sess.run(None, {"x": x.astype(np.float32)})[1][:, 1]
    return {"converted": True, "max_abs_dev": float(np.max(np.abs(got - model.predict_proba(x)[:, 1])))}


rng = np.random.default_rng(20261117)
x = rng.normal(size=(2000, 8))
y = (x[:, 0] + rng.normal(size=2000) > 0).astype(int)
x_nan = x.copy()
x_nan[rng.random(x.shape) < 0.03] = np.nan
print(json.dumps({
    "versions": {"sklearn": sklearn.__version__, "skl2onnx": skl2onnx.__version__, "onnx": onnx.__version__, "onnxruntime": ort.__version__},
    "bare_no_missing": probe(HistGradientBoostingClassifier(random_state=0), x, y),
    "bare_with_missing": probe(HistGradientBoostingClassifier(random_state=0), x_nan, y),
    "pipeline_imputer": probe(make_pipeline(SimpleImputer(strategy="median"), HistGradientBoostingClassifier(random_state=0)), x_nan, y),
}, indent=2))
