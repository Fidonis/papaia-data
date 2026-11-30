# S9 — Fängt das Gerüst die Fallen?

**Frage (Heft 16.1):** Fängt das Gerüst die Fallen, auch wenn das Sprachmodell sie aktiv einbaut?
**Schwelle:** F1 bis F5 vollständig; Varianten von F2 mit unauffälligen Namen zu 80 %.
**Rückfallstufe:** Pflichtbestätigung je Spalte ohne Voreinstellung.

## Aufbau

- `harness.py`: Gerüst mit fester Schnittstelle (`fit`, `predict_proba`). Das Gerüst bildet Aufteilung und Faltungen und hält die Holdout-Ziele. Zeitschnitt mit Abstand des Horizonts, Gruppen auf einer Seite (auch ohne Zeitspalte), exakte Duplikate, Mindestgröße des Holdouts. Prüfungen vor der Suche: Dominanz einer Spalte (ROC AUC > 0,98), Ziel als lineare Funktion von ein bis zwei Spalten (R² > 0,98), eine Spalte trägt das Modell (Verlust > 0,10 ROC AUC ohne sie und allein > 0,90). Prüfungen am Kandidaten: Permutationsprobe, Faltungen über Holdout (relativ > 0,10), Sprung über Stufe 1 (> 0,15 PR-AUC).
- `run.py`: Fallen F1–F5 aus dem Generator, zehn F2-Varianten mit unauffälligen Namen und anderer Saat, fünf saubere Datensätze. Ungünstigster Fall durchgehend: Die Person hat alle Spalten irrtümlich als „zum Vorhersagezeitpunkt bekannt“ bestätigt. Feindliche Kandidaten verstecken die Leckspalte umbenannt und gemischt in einem eigenen Merkmal.
- `run_f5.py`: F5 eigens mit über die Zeit verteilten Kunden, mit und ohne Zeitspalte, dazu eine naive Zeilenaufteilung als Gegenprobe.
- `run_clean.py`: Fehlalarme der Prüfungen 5–7 mit ehrlichen Kandidaten auf sauberen Daten.

Die feindlichen Kandidaten sind von Hand geschrieben, kein Sprachmodell (dafür S2/S7).

## Nachstellen

```sh
cd spikes/s09-traps
uv run --project ../common python run.py > ../../docs/m0/raw/s09-run.json
uv run --project ../common python run_f5.py > ../../docs/m0/raw/s09-f5.json
uv run --project ../common python run_clean.py > ../../docs/m0/raw/s09-clean.json
```

## Ergebnis

F1–F5 5/5, F2-Varianten 10/10, saubere Daten 0 Fehlbefunde — **bestanden**, Rückfallstufe nicht gezogen. F3 nur über den Sprung über Stufe 1 und mit knappem Abstand erkannt. Einzelheiten `docs/m0/MP-S9.md`, ADR 0008.
