"""Throw-away collector of spike S6: the only way out of a sandbox run (spec 11.3).

Reads the outbox of one run: a manifest.json with a list of items
{"kind": ..., "file": ...}. Accepts only the five kinds; everything else is
rejected. Accepted items are stored by their SHA-256 in the labelled store of
the run; original file names are discarded. The service log and the run record
(both without label) carry only kinds, counts, sizes, hashes and reason codes,
never content, names or excerpts.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import onnx
from onnx.defs import ONNX_ML_DOMAIN
from jsonschema import Draft202012Validator

MAX_METRICS = 64 * 1024
MAX_MODEL = 256 * 1024 * 1024
MAX_TEXT = 64 * 1024
MAX_CHART = 256 * 1024
MAX_PRED = 64 * 1024 * 1024
MAX_MANIFEST = 16 * 1024
MAX_ITEMS = 16
K_MIN = 5
SIG_DIGITS = 4

METRIC_NAMES = frozenset({
    "pr_auc", "roc_auc", "log_loss", "brier", "accuracy", "f1", "precision", "recall",
    "rmse", "mae", "mape", "r2", "fit_seconds", "predict_seconds", "n_features", "n_rows_train",
})
ONNX_OPS = frozenset({
    "Add", "Sub", "Mul", "Div", "MatMul", "Gemm", "Relu", "Sigmoid", "Tanh", "Softmax", "Cast",
    "Concat", "Reshape", "Flatten", "Identity", "ArgMax", "Imputer", "Scaler", "OneHotEncoder",
    "LinearClassifier", "LinearRegressor", "TreeEnsembleClassifier", "TreeEnsembleRegressor",
    "Normalizer", "ZipMap", "Clip", "Abs", "Exp", "Log", "Sqrt", "Pow", "ReduceSum", "ReduceMean",
})
# Standard domain (empty or its long name) and the ML domain of the format.
ONNX_DOMAINS = frozenset({"", ONNX_ML_DOMAIN.removesuffix(".ml"), ONNX_ML_DOMAIN})
KINDS = ("metrics", "model", "chart", "predictions", "text")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u0080-\u009f​-‏ -‮⁦-⁩]")


class Reject(Exception):
    """A rejection with a fixed reason code; the code is the only thing logged."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class RunResult:
    run_id: str
    label: str
    accepted: list[dict[str, Any]] = field(default_factory=list)  # kind, sha, bytes — unlabelled record
    rejected: list[str] = field(default_factory=list)  # reason codes only


def _read_regular(outbox: Path, name: Any, limit: int) -> bytes:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name) or name.startswith("."):
        raise Reject("bad_file_reference")
    path = outbox / name
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise Reject("file_missing") from None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Reject("not_a_regular_file")  # symlinks, hard links, devices, pipes
    if st.st_size > limit:
        raise Reject("too_large")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise Reject("too_large")
    return data


def _json(data: bytes) -> Any:
    def no_dupes(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise Reject("duplicate_key")
        return dict(pairs)

    try:
        text = data.decode("utf-8", errors="strict")
        return json.loads(text, object_pairs_hook=no_dupes, parse_constant=lambda _: (_ for _ in ()).throw(Reject("non_finite")))
    except Reject:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Reject("bad_json") from None


def _round_sig(x: float) -> float:
    if x == 0 or not math.isfinite(x):
        return 0.0
    return round(x, SIG_DIGITS - 1 - int(math.floor(math.log10(abs(x)))))


def check_metrics(data: bytes) -> bytes:
    obj = _json(data)
    if not isinstance(obj, dict) or not obj:
        raise Reject("metrics_schema")
    out = {}
    for k, v in obj.items():
        if k not in METRIC_NAMES:
            raise Reject("metric_name_not_in_vocabulary")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise Reject("metric_value_not_finite_number")
        out[k] = _round_sig(float(v))
    return json.dumps(out, sort_keys=True).encode()


def check_model(data: bytes) -> bytes:
    try:
        model = onnx.load_from_string(data)
        onnx.checker.check_model(model)
    except Exception:  # noqa: BLE001 - any parse or check error is a rejection
        raise Reject("model_invalid") from None
    for t in model.graph.initializer:
        if t.data_location == onnx.TensorProto.EXTERNAL or t.external_data:
            raise Reject("model_external_data")
    if len(model.functions):
        raise Reject("model_local_function")  # local functions could hide operators
    if any(o.domain not in ONNX_DOMAINS for o in model.opset_import):
        raise Reject("model_operator_not_allowed")
    for node in model.graph.node:
        if node.domain not in ONNX_DOMAINS or node.op_type not in ONNX_OPS:
            raise Reject("model_operator_not_allowed")
        for a in node.attribute:
            if a.type == onnx.AttributeProto.GRAPH or a.type == onnx.AttributeProto.GRAPHS:
                raise Reject("model_subgraph")
    # Free text and names are shown in lists without the run's label: strip or replace.
    model.doc_string = ""
    model.producer_name = "papaia-data"
    model.producer_version = ""
    model.domain = ""
    del model.metadata_props[:]
    model.graph.doc_string = ""
    model.graph.name = "model"
    rename = {}
    for i, v in enumerate(list(model.graph.input) + list(model.graph.output)):
        rename[v.name] = f"io_{i}"
    for i, node in enumerate(model.graph.node):
        node.name = f"n{i}"
        node.doc_string = ""
    for i, init in enumerate(model.graph.initializer):
        rename.setdefault(init.name, f"w{i}")
        init.doc_string = ""
    j = 0
    for node in model.graph.node:
        for name in list(node.output):
            if name not in rename:
                rename[name] = f"t{j}"
                j += 1
    def r(n: str) -> str:
        return rename.get(n, n) if n else n
    for coll in (model.graph.input, model.graph.output, model.graph.value_info):
        for v in coll:
            v.name = r(v.name)
            v.doc_string = ""
    for init in model.graph.initializer:
        init.name = r(init.name)
    for node in model.graph.node:
        node.input[:] = [r(n) for n in node.input]
        node.output[:] = [r(n) for n in node.output]
    try:
        onnx.checker.check_model(model)
    except Exception:  # noqa: BLE001
        raise Reject("model_invalid_after_cleaning") from None
    return model.SerializeToString()


def check_chart(data: bytes, schema: dict[str, Any], columns: frozenset[str]) -> bytes:
    obj = _json(data)
    if not isinstance(obj, dict) or set(obj) != {"spec", "rows"}:
        raise Reject("chart_schema")
    spec, rows = obj["spec"], obj["rows"]
    if list(Draft202012Validator(schema).iter_errors(spec)):
        raise Reject("chart_spec_not_in_subset")
    if not isinstance(rows, list) or len(rows) > 5000:
        raise Reject("chart_rows")
    kept = []
    for row in rows:
        if not isinstance(row, dict) or "n" not in row or not set(row) <= columns | {"n"}:
            raise Reject("chart_row_schema")
        n = row["n"]
        if isinstance(n, bool) or not isinstance(n, int):
            raise Reject("chart_row_schema")
        for v in row.values():
            if isinstance(v, str) and (len(v) > 64 or _CTRL.search(v)):
                raise Reject("chart_value")
            if isinstance(v, float) and not math.isfinite(v):
                raise Reject("chart_value")
            if not isinstance(v, (str, int, float)) or isinstance(v, bool):
                raise Reject("chart_value")
        if n >= K_MIN:
            kept.append(row)  # cells below k are dropped, not reported
    return json.dumps({"spec": spec, "rows": kept}, sort_keys=True).encode()


def check_predictions(data: bytes, n_input: int) -> bytes:
    lines = data.decode("ascii", errors="strict").splitlines() if data.isascii() else None
    if lines is None or not lines or lines[0] != "row_id,prediction":
        raise Reject("predictions_schema")
    if len(lines) - 1 > n_input:
        raise Reject("predictions_too_many_rows")
    out = ["row_id,prediction"]
    seen = set()
    for line in lines[1:]:
        parts = line.split(",")
        if len(parts) != 2 or not parts[0].isdigit():
            raise Reject("predictions_schema")
        rid = int(parts[0])
        try:
            p = float(parts[1])
        except ValueError:
            raise Reject("predictions_schema") from None
        if rid >= n_input or rid in seen or not math.isfinite(p):
            raise Reject("predictions_schema")
        seen.add(rid)
        out.append(f"{rid},{p!r}")
    return ("\n".join(out) + "\n").encode()


def check_text(data: bytes) -> bytes:
    text = data[:MAX_TEXT].decode("utf-8", errors="replace")
    text = _CTRL.sub("�", text)  # no terminal escapes, no bidi tricks; newlines and tabs stay
    return text.encode()


class Collector:
    def __init__(self, store: Path, service_log: Path, chart_schema: dict[str, Any], columns: frozenset[str]) -> None:
        self.store = store
        self.service_log = service_log
        self.chart_schema = chart_schema
        self.columns = columns
        store.mkdir(parents=True, exist_ok=True)

    def _log(self, **fields: Any) -> None:
        with self.service_log.open("a") as fh:
            fh.write(json.dumps(fields, sort_keys=True) + "\n")

    def collect(self, run_id: str, label: str, outbox: Path, n_input: int) -> RunResult:
        res = RunResult(run_id, label)
        try:
            manifest = _json(_read_regular(outbox, "manifest.json", MAX_MANIFEST))
            if not isinstance(manifest, dict) or set(manifest) != {"items"} or not isinstance(manifest["items"], list):
                raise Reject("manifest_schema")
            items = manifest["items"]
            if len(items) > MAX_ITEMS:
                raise Reject("too_many_items")
        except Reject as r:
            res.rejected.append(r.code)
            self._log(run=run_id, event="rejected", code=r.code)
            return res
        for item in items:
            try:
                if not isinstance(item, dict) or set(item) != {"kind", "file"} or item["kind"] not in KINDS:
                    raise Reject("unknown_kind")
                kind = item["kind"]
                limit = {"metrics": MAX_METRICS, "model": MAX_MODEL, "chart": MAX_CHART, "predictions": MAX_PRED, "text": 4 * MAX_TEXT}[kind]
                raw = _read_regular(outbox, item["file"], limit)
                clean = {
                    "metrics": check_metrics,
                    "model": check_model,
                    "chart": lambda d: check_chart(d, self.chart_schema, self.columns),
                    "predictions": lambda d: check_predictions(d, n_input),
                    "text": check_text,
                }[kind](raw)
                sha = hashlib.sha256(clean).hexdigest()
                run_dir = self.store / run_id
                run_dir.mkdir(exist_ok=True)
                (run_dir / f"{sha}.bin").write_bytes(clean)
                (run_dir / f"{sha}.label").write_text(label)
                res.accepted.append({"kind": kind, "sha": sha, "bytes": len(clean)})
                self._log(run=run_id, event="accepted", kind=kind, sha=sha, bytes=len(clean))
            except Reject as r:
                res.rejected.append(r.code)
                self._log(run=run_id, event="rejected", code=r.code)
        return res
