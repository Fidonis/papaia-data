# MP-S10 — Verstehen Laien das Urteil? (vorbereitet)

**Stand: vorbereitet, nicht gemessen.** Ohne Testpersonen gibt es keinen Messwert. Erzeugt sind die zehn Berichte, der Schlüssel, der Fragebogen und die Auswertung.

**Datum:** 18.11.2026 · **Befehl:** `cd spikes/s10-verdict && uv run --project ../common python make_reports.py` → `docs/m0/raw/s10-reports.json`, Berichte unter `spikes/s10-verdict/reports/`.

## Die zehn Berichte

| Bericht | Szenario | Urteil | Warnzeichen | Treffer je 100 Warnungen, Modell / Regel | Erkannt von 100, Modell / Regel |
|---|---|---|---|---|---|
| 01 | sauber, 600 Kunden | Gelb | schwankend | 54 / 39 | 52 / 38 |
| 02 | nur Rauschen | Rot | nicht besser | 37 / 35 | 37 / 36 |
| 03 | Zielkopie (F1) | Rot | zu gut | 89 / 48 | 100 / 54 |
| 04 | Mahnstufe (F2) | Rot | zu gut; Merkmal unbekannt | 93 / 50 | 98 / 52 |
| 05 | 40 Kunden | Absage | — | — | — |
| 06 | sauber, 1.500 Kunden | Grün | — | 55 / 41 | 53 / 39 |
| 07 | Zeitleck (F3) | Rot | zu gut | 75 / 48 | 71 / 45 |
| 08 | Verhaltenswechsel | Rot | nicht besser | 36 / 31 | 36 / 33 |
| 09 | sauber, 900 Kunden | Grün | — | 50 / 38 | 47 / 35 |
| 10 | 70 Kunden | Absage | — | — | — |

## Befunde beim Bau (gelten für das Urteil im Produkt)

1. **Ampel und Vergleichssatz müssen auf denselben Zahlen stehen.** Im ersten Entwurf richtete sich die Ampel nach der PR-AUC, der Satz nach dem Arbeitspunkt. Bei sauberen Daten zeigte die Ampel Grün, während der Satz das Modell schlechter als die Regel nannte (45 gegen 47). Jetzt gilt für beides der Arbeitspunkt: gleich viele Warnungen, so viele, wie im Training Verspätungen vorkamen.
2. **Eine starke einfache Regel ist schwer zu schlagen.** Auf den Daten des gemeinsamen Generators war das Modell nirgends um 5 von 100 besser als „wer schon öfter zu spät gezahlt hat, zuerst“. Grüne Berichte entstanden erst mit einem eigenen Merkmal (Lastschrift). Für das Produkt heißt das: Die Vergleichslinie muss eine fachlich vernünftige Regel enthalten, sonst sieht jedes Modell gut aus.
3. **Das Warnzeichen „schwankend“ ist so nicht verlässlich.** Auch die Prüfung gegen zufällig gemischte Monate (95. Perzentil) half nicht. Das Zeichen schlug bei einem sauberen Satz an (Bericht 01: 0,42 gegen 0,33 durch Zufall) und blieb beim absichtlichen Verhaltenswechsel stumm (Bericht 08: 0,11). Dort zieht stattdessen „nicht besser“. Monate mit wenigen hundert Rechnungen tragen keine stabile PR-AUC. Für M1: Backtest mit rollierendem Ursprung (Heft 9.2) und mehr Zeilen je Abschnitt, Schwelle an Läufen mit bekannter Drift einstellen.
4. Der Sprung-Test vergleicht hier mit der Regel (mehr als 25 von 100 zusätzlich erkannt), nicht mit Stufe 1 wie im Gerüst (ADR 0008). Das Zeitleck wird so gefunden (71 gegen 45).

## Durchführung (Braucht die Produktverantwortung)

Fünf Personen aus Zielbranchen, je etwa 30 Minuten, Ablauf nach `fragebogen.md`, Reihenfolge je Person gemischt. Die Auswertung ist mit erfundenen Antworten auf ihre Rechnung geprüft (keine Testpersonen).
