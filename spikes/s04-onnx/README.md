# S4 — Überführbarkeit nach ONNX

**Frage (Heft 16.1):** Welcher Anteil der Verfahren lässt sich samt Vorverarbeitung nach ONNX überführen, mit gleicher Vorhersage?
**Schwelle:** mindestens 90 % der Referenz-Pipelines; Abweichung höchstens 1e-5.
**Rückfallstufe:** skops mit Typliste und Stapelvorhersage in der Sandbox.

## Aufbau

22 Referenz-Pipelines (`run.py`, Liste `REFERENCE`): die Verfahren der Stufe 1 und typische weitere Verfahren für Klassifikation, Regression, Auffälligkeiten und Gruppenbildung, jeweils mit Vorverarbeitung (Median-Imputation, Standardisierung, One-Hot-Kodierung; zweimal zusätzlich Polynom-Merkmale). Training auf 2.400 synthetischen Zeilen mit 3 % fehlenden Werten, Vergleich auf 600 zurückgehaltenen Zeilen. Verglichen wird die bewertete Ausgabe: Wahrscheinlichkeit der positiven Klasse, Regressionswert, Auffälligkeitswert (`score_samples`), Gruppennummer. Erst doppelte, dann einfache Genauigkeit. Opsets: Standard 18, `ai.onnx.ml` 3.

Zeitreihenverfahren (exponentielle Glättung, Theta, Croston/TSB) sind nicht in der Menge: Für sie gibt es keinen Konverter; eine Prognose ist ohnehin eine Tabelle (Heft E11: Stapel in der Sandbox).

## Nachstellen

```sh
cd spikes/s04-onnx
uv run --project ../common python run.py > ../../docs/m0/raw/s04-run.json
```

## Ergebnis

19 von 22 (86,4 %) — **Schwelle verfehlt**. Rückfallstufe gezogen (ADR 0006). Einzelheiten `docs/m0/MP-S4.md`.
