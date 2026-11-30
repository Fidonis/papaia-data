# MP-S3 — Rechen-Engine und Vergleichslinie

**Datum:** 17./18.11.2026 · **Rechner:** Entwicklungsrechner, macOS 26.3, arm64, 16 Kerne, 128 GiB, nativ (kein Container) · **DuckDB** 2.0.0, scikit-learn 1.9.1 · **Keine Referenzhardware** (nicht benannt, Heft 16.5).

## Befehle und Rohdaten

| Teil | Befehl (in `spikes/s03-engine`) | Rohdaten |
|---|---|---|
| A, B | `uv run --project ../common python run.py` | `docs/m0/raw/s03-run.json`, Laufzeit `raw/s03-run.stderr.txt` (19:00 min gesamt) |
| Rückfall | `uv run --project ../common python fallback.py` | `docs/m0/raw/s03-fallback.json` |

## Ergebnisse gegen die Schwellen

| Messgröße | Wert | Schwelle | Ergebnis |
|---|---|---|---|
| Lake | 50.000.000 Zeilen × 50 Spalten, 9,06 GB Parquet (zstd), SHA-256 `14218b22…` | — | — |
| p50 / p95 / max, 15 parallel, 300 Abfragen, direkt auf dem Lake | 1,615 / **3,317** / 3,981 s | p95 < 3 s | **verfehlt** |
| Spitzenspeicher des Prozesses | 2,61 GB | Grenze 4 GB | eingehalten |
| p50 / p95 / max, Rückfall (Tagesaggregate 4,38 Mio. bzw. 5,47 Mio. Zeilen) | 0,088 / **0,156** / 0,192 s | p95 < 3 s | bestanden |
| Aufbereitung der Aggregate | 2,2 s | — | — |
| Stufe 1, 6 Einstellungen × 5 Faltungen, 100.000 × 50 | **618,5 s** | ≤ 900 s auf 8 Kernen | bestanden |
| Wiederholung Stufe 1 | alle PR-AUC auf 6 Stellen gleich | AR-20, ML-08 | bestanden |

## Einordnung

- Die Abfragen lesen direkt aus einer 9-GB-Datei; DuckDB hält bei 4 GB Grenze keine Spalten zwischen den Abfragen vor. Auf dem Entwicklungsrechner (schnelle SSD, Apple-Prozessor) dürfte das eher günstiger sein als auf einer Kunden-VM; der knappe Fehlschlag ist deshalb ernst zu nehmen.
- Teil B: Random Forest mit `n_jobs=8`, Gradient Boosting mit OpenMP, logistische Regression einkernig. Auf 8 echten Kernen einer Kunden-VM ist mit längerer Laufzeit zu rechnen; der Abstand zur Schwelle beträgt 31 %.
- Nicht gemessen: Lauf in einem Container mit `--cpus=8 --memory=4g`, Last durch gleichzeitiges Training (NF-07), Klasse L.

## Entscheidung

Rückfallstufe gezogen: ADR 0005.
