# MP-S4 — Überführbarkeit nach ONNX

**Datum:** 18.11.2026 · **Rechner:** Entwicklungsrechner (macOS, arm64) · scikit-learn 1.9.1, skl2onnx 1.20.0, onnx 1.23.2, onnxruntime 1.32.0.

## Befehle und Rohdaten

| Lauf | Befehl (in `spikes/s04-onnx`) | Rohdaten |
|---|---|---|
| Hauptlauf | `uv run --project ../common python run.py` | `docs/m0/raw/s04-run.json` |
| Gegenprobe mit onnx 1.17.0 | `uv run --project ../common --with onnx==1.17.0 python run.py` | `docs/m0/raw/s04-run-onnx1.17.json` (gleiches Ergebnis; die Version steht nur im Befehl und in der Installationszeile von `raw/s04-run-onnx1.17.stderr.txt`, nicht in der JSON-Datei) |
| Nachprobe Histogramm-Gradient-Boosting | `uv run --project ../common python hgb_probe.py` | `docs/m0/raw/s04-hgb-probe.json` |

Vorläufe scheiterten an Opset 4 der ONNX-ML-Domäne und an einer falsch zugeordneten Ausgabe des Isolation Forest (Fehler im Spike-Code, nicht im Verfahren); ihre Ausgaben sind nicht aufbewahrt und zählen nicht. Gültig ist der Hauptlauf oben.

## Ergebnisse

| Pipeline | Aufgabe | Genauigkeit | max. Abweichung | ≤ 1e-5 |
|---|---|---|---|---|
| clf_logreg | Klassifikation | einfach | 1,0e-07 | ja |
| clf_rf | Klassifikation | einfach | 3,2e-07 | ja |
| clf_hgb | Klassifikation | — | Konverter bricht ab | nein |
| clf_gb | Klassifikation | einfach | 1,0e-07 | ja |
| clf_extratrees | Klassifikation | einfach | 2,6e-07 | ja |
| clf_tree | Klassifikation | einfach | 2,6e-08 | ja |
| clf_knn | Klassifikation | einfach | 2,8e-08 | ja |
| clf_svc_rbf | Klassifikation | einfach | 8,0e-07 | ja |
| clf_nb | Klassifikation | einfach | 1,0e-06 | ja |
| clf_mlp | Klassifikation | einfach | 1,8e-07 | ja |
| clf_poly_logreg | Klassifikation | einfach | 3,5e-07 | ja |
| clf_logreg_balanced | Klassifikation | einfach | 1,2e-07 | ja |
| reg_ridge | Regression | einfach | 1,8e-06 | ja |
| reg_lasso | Regression | einfach | 1,5e-06 | ja |
| reg_rf | Regression | einfach | 3,1e-06 | ja |
| reg_hgb | Regression | — | Konverter bricht ab | nein |
| reg_gb | Regression | einfach | 2,4e-06 | ja |
| reg_knn | Regression | einfach | 8,9e-07 | ja |
| reg_svr | Regression | einfach | **1,5e-05** | nein |
| reg_poly_ridge | Regression | einfach | 6,4e-06 | ja |
| anom_isoforest | Auffälligkeit | einfach | 1,9e-07 | ja |
| clu_kmeans | Gruppenbildung | einfach | 0 | ja |

**Anteil 19/22 = 86,4 % gegen Schwelle 90 %: verfehlt.**

## Befunde

1. **Histogramm-Gradient-Boosting** (Klassifikation und Regression) scheitert beim Erzeugen des Baumknotens (`ValueError: Unable to create node 'TreeEnsembleClassifier' …`, Ursache `Field onnx.AttributeProto.ints: Expected an int, got a boolean`). Die Nachprobe `hgb_probe.py` (Rohdaten `raw/s04-hgb-probe.json`) zeigt: Es scheitert auch das bloße Verfahren ohne Pipeline und ohne fehlende Werte. Gleiches Ergebnis mit onnx 1.17.0. Ursache liegt im Zusammenspiel von scikit-learn 1.9.1 und skl2onnx 1.20.0; nicht weiter eingegrenzt.
2. **Doppelte Genauigkeit** scheitert für jede Pipeline mit Imputation: onnxruntime hat keinen Kern `Imputer` für `double`. Bäume liefern in onnxruntime nur `float`. Alles Bestandene läuft in einfacher Genauigkeit.
3. **SVR** verfehlt 1e-5 knapp (1,5e-5) wegen einfacher Genauigkeit.
4. Die Schwelle 1e-5 absolut ist bei Regressionszielen in großen Einheiten (Euro) strenger als bei Wahrscheinlichkeiten; eine relative Toleranz wäre fachlich passender. Nicht geändert, nur berichtet.

## Entscheidung

Rückfallstufe gezogen: ADR 0006.
