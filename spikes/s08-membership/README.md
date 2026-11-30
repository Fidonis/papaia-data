# S8 — Rückschlusstest auf Mitgliedschaft

**Frage (Heft 16.1):** Ist ein Rückschlusstest auf Mitgliedschaft für Tabellenmodelle machbar?
**Schwelle:** Angriffsgüte (AUC) höchstens 0,60; Laufzeit höchstens 10 Minuten.
**Rückfallstufe:** keine Herabstufung in 1.0.

## Aufbau

`run.py` setzt drei veröffentlichte Angriffe neu nach ihrer Beschreibung um:

- **loss:** Schwelle auf die Wahrscheinlichkeit der wahren Klasse.
- **shadow:** 8 Schattenmodelle auf zufälligen Hälften eines eigenen Datenpools; Angriffsklassifikator auf sortierte Wahrscheinlichkeiten, Wahrscheinlichkeit der wahren Klasse und Klasse.
- **lr_offline:** Likelihood-Verhältnis offline. Je Zielzeile die Verteilung ihrer Konfidenz (Logit) unter 16 Schattenmodellen, die sie nicht gesehen haben; Wert = standardisierter Abstand des Zielmodells.

Ergebnis eines Modells ist die höchste AUC über alle Angriffe, mit auf zwei Stellen gerundeten (SE-25) und mit ungerundeten Wahrscheinlichkeiten. Daten: `wide_classification` aus `spikes/common` (50 Merkmale), Mitglieder und Nicht-Mitglieder je N, Schattenpool 2N. Modelle: Stufe-1-Raster und zwei auswendig lernende Gegenproben (1-NN, voll gewachsener Random Forest).

## Nachstellen

```sh
cd spikes/s08-membership
uv run --project ../common python run.py > ../../docs/m0/raw/s08-run.json
S8_MEMBERS=100000 S8_MODELS=logreg_C1,rf_200_d12,hgb_lr0.1,hgb_lr0.05_l63 \
  uv run --project ../common python run.py > ../../docs/m0/raw/s08-run-100k.json
```

## Ergebnis

Laufzeit höchstens 187 s, also **machbar**. Die AUC-Schwelle 0,60 hängt von Modell und Datenmenge ab. Bei 10.000 Zeilen hält sie nur die logistische Regression, bei 100.000 Zeilen auch Gradient Boosting. Der Random Forest hält sie in keinem Fall, die Gegenproben schlagen deutlich an. Rückfallstufe nicht gezogen; der Test entscheidet je Modell (ADR 0012). Einzelheiten `docs/m0/MP-S8.md`.
