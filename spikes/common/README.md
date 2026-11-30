# spikes/common — shared spike project

Seeded synthetic data generators (`spikecommon.gen`) and a minimal client for
the model gateway (`spikecommon.llm`) used by the M0 spikes. Throw-away code;
nothing here is copied into the product without review.

## Packages

Checked by `make check-licenses` against `license-allowlist.toml`. Table
generated with
`uv run --locked python ../../scripts/check_licenses.py --allowlist ../../license-allowlist.toml --project . --ignore spike-common --markdown`.

| Package | Version | License (metadata) | Scope |
|---|---|---|---|
| asyncpg | 0.32.0 | Apache-2.0 | runtime |
| attrs | 26.1.0 | MIT | runtime |
| cloudpickle | 3.1.2 | BSD License | runtime |
| duckdb | 2.0.0 | MIT License | runtime |
| flatbuffers | 25.12.19 | Apache Software License | runtime |
| formulaic | 1.2.2 | MIT | runtime |
| interface_meta | 2.0.1 | MIT | runtime |
| joblib | 1.6.0 | BSD-3-Clause | runtime |
| jsonschema | 4.26.0 | MIT | runtime |
| jsonschema-specifications | 2025.9.1 | MIT | runtime |
| ml_dtypes | 0.7.0 | Apache-2.0 | runtime |
| narwhals | 2.29.0 | MIT | runtime |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | runtime |
| onnx | 1.23.2 | Apache-2.0 | runtime |
| onnxruntime | 1.32.0 | MIT License | runtime |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | runtime |
| pandas | 3.1.1 | BSD-3-Clause | runtime |
| patsy | 1.0.3 | BSD License | runtime |
| protobuf | 7.36.2 | 3-Clause BSD License | runtime |
| psutil | 7.2.2 | BSD-3-Clause | runtime |
| pyarrow | 26.0.1 | Apache-2.0 | runtime |
| python-dateutil | 4.0.0 | BSD-3-Clause | runtime |
| referencing | 0.37.0 | MIT | runtime |
| rpds-py | 2026.9.1 | MIT | runtime |
| scikit-learn | 1.9.1 | BSD-3-Clause | runtime |
| scipy | 1.18.1 | BSD License | runtime |
| skl2onnx | 1.20.0 | Apache Software License | runtime |
| statsmodels | 0.15.0 | BSD-3-Clause | runtime |
| threadpoolctl | 3.8.0 | BSD-3-Clause | runtime |
| typing_extensions | 4.16.0 | PSF-2.0 | runtime |
| tzdata | 2026.6 | Apache-2.0 | runtime |
| wrapt | 2.5.2 | BSD-2-Clause | runtime |
