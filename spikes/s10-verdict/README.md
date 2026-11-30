# S10 — Verstehen Laien das Urteil?

**Frage (Heft 16.1):** Fünf Personen aus Zielbranchen beurteilen zehn Berichte.
**Schwelle:** 8 von 10 richtig je Person.
**Rückfallstufe:** Bericht kürzen auf Ampel, einen Vergleichssatz, eine Empfehlung.

## Aufbau

- `make_reports.py`: zehn Läufe auf synthetischen Rechnungen (feste Saat, `spikecommon.gen.invoices`). Je Lauf gibt es eine Zeitteilung, eine einfache Regel (Kunden nach Zahl früherer Verspätungen) und ein Gradient-Boosting-Modell. Beide warnen gleich oft, nämlich so oft, wie im Training Verspätungen vorkamen. Das Urteil folgt festen Regeln mit den vier Warnzeichen aus Heft 9.1 (10) und der Absage aus 9.1 (8). Ausgabe: `reports/report-NN.md` (deutsch) und `key.json`.
- `fragebogen.md`: Ablauf, drei Fragen je Bericht, Wertung, Datenschutz.
- `evaluate.py`: wertet `answers.csv` gegen `key.json` aus, je Person und je Bericht.

Szenarien: sauber (3, mit dem zulässigen Merkmal Lastschrift), nur Rauschen, Zielkopie (F1), Mahnstufe (F2), Zeitleck (F3), Verhaltenswechsel ab Mitte des zweiten Jahres, zweimal zu wenig Daten.

## Nachstellen

```sh
cd spikes/s10-verdict
uv run --project ../common python make_reports.py > ../../docs/m0/raw/s10-reports.json
python3 evaluate.py answers.csv      # nach der Befragung
```

## Ergebnis

**Vorbereitet, nicht gemessen** (keine Testpersonen). Die Berichte sind erzeugt; zwei Befunde am Urteil selbst stehen in `docs/m0/MP-S10.md`.
