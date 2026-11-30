# S2 — Lokale Code-Modelle gegen die Vergleichslinie

**Frage (Heft 16.1):** Welche lokalen Code-Modelle (drei bis vier, zwei Größenklassen) erzeugen lauffähige und methodisch saubere Abläufe, verglichen mit der Vergleichslinie?
**Schwelle:** lauffähig nach höchstens 3 Versuchen in 80 % der Aufgaben; kein Leck erreicht die Freigabe; Gewinn gegenüber Stufe 1 in mindestens 20 % der Aufgaben.
**Rückfallstufe:** lokal nur Vergleichslinie; freier Code über ein freigegebenes externes Modell bis Klasse `internal` (AN8).

## Aufbau

- 12 Klassifikationsaufgaben aus den Generatoren mit fester Saat: 3 saubere Rechnungsdatensätze, 3 mit Falle (F1 Zielkopie, F2 Mahnstufe unter anderem Namen, F3 Zeitleck), 6 breite Tabellen mit 20 bis 45 Merkmalen und Einheiten zu je drei Zeilen.
- Das Gerüst aus S9 (`../s09-traps/harness.py`, mit Prüfung 2b) teilt die Daten, prüft vor der Suche und hält den Holdout. Stufe 1 sieht dieselben Spalten wie das Modell.
- Das Modell bekommt Auftrag, Schema mit Kennwerten (keine Zeilen) und schreibt ein Skript. Das Skript läuft im Runner-Image (`papaia-data-runner:m0`) ohne Netz, nur lesend, ohne Capabilities und muss Vorhersagen für den Holdout schreiben. Fehlermeldungen gehen als Daten zurück, höchstens drei Versuche. Bewertet wird nur im Gerüst.
- Modelle: die Attrappe `template` (festes Gradient-Boosting-Skript) prüft den Aufbau; echte Modelle über `DATA_LLM_BASE_URL`, `DATA_LLM_API_KEY`, `DATA_LLM_MODELS`.

## Nachstellen

```sh
cd spikes/s02-models
DATA_LLM_BASE_URL=… DATA_LLM_API_KEY=… DATA_LLM_MODELS=modell-a,modell-b \
  uv run --project ../common python run.py > ../../docs/m0/raw/s02-run.json
```

Ohne diese Variablen läuft nur die Attrappe (Probelauf).

## Ergebnis

**Vorbereitet, nicht gemessen** (kein Sprachmodell-Zugang). Einzelheiten `docs/m0/MP-S2.md`.
