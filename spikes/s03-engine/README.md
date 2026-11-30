# S3 — Rechen-Engine und Vergleichslinie

**Frage (Heft 16.1):** Tragen Rechen-Engine und Vergleichslinie das Mengengerüst auf Referenzhardware ohne GPU?
**Schwelle:** AR-27 bei 4 GB Speichergrenze (p95 < 3 s bei 15 gleichzeitigen Auswertungen auf 50 Mio. Zeilen); Stufe 1 auf 100.000 × 50 in höchstens 15 Minuten auf 8 Kernen.
**Rückfallstufe:** vorverdichtete Tabellen je Dashboard; Teilstichprobe mit Hinweis.

## Aufbau

- `run.py` Teil A: 50 Mio. synthetische Verkaufszeilen (50 Spalten, Generator `spikes/common`, feste Saat) als eine Parquet-Datei, benannt nach ihrem SHA-256. DuckDB nur im Arbeitsspeicher (keine Datenbankdatei), `memory_limit=4GB`, 8 Threads, Sicht über die Datei. Vier Dashboard-Fragen (Umsatz je Warengruppe und Monat, Top-Artikel je Quartal, Wärmekarte Filiale × Gruppe, Wochenreihe), jede mit k-Minimum 5 im `HAVING`. 15 Threads mit je eigener Verbindung auf dieselbe Datenbank, je 20 Abfragen.
- `run.py` Teil B: Stufe 1 (logistische Regression in 2, Random Forest in 2, Gradient Boosting in 2 Einstellungen; 5 Faltungen; feste Saat) auf 100.000 × 50, zweimal hintereinander.
- `fallback.py`: Rückfallstufe; zwei Tagesaggregate aus dem Lake, dieselbe Last.

## Nachstellen

```sh
cd spikes/s03-engine
uv run --project ../common python run.py > ../../docs/m0/raw/s03-run.json
uv run --project ../common python fallback.py > ../../docs/m0/raw/s03-fallback.json
```

## Ergebnis

Messprotokoll `docs/m0/MP-S3.md`. Teil A verfehlt die Schwelle knapp (p95 3,32 s), Teil B besteht (619 s), die Rückfallstufe besteht (p95 0,16 s). **Rückfallstufe gezogen:** Dashboards lesen vorverdichtete Tabellen (ADR 0005). Gemessen auf dem Entwicklungsrechner (macOS, arm64), nicht auf Referenzhardware.
