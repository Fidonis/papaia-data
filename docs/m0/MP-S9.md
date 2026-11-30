# MP-S9 — Fängt das Gerüst die Fallen?

**Datum:** 18.11.2026 · **Rechner:** Entwicklungsrechner (macOS, arm64) · scikit-learn 1.9.1 · Generator `spikes/common` (Saat 20261117).

## Befehle und Rohdaten (in `spikes/s09-traps`)

| Teil | Befehl | Rohdaten |
|---|---|---|
| F1–F5, F2-Varianten, saubere Daten | `uv run --project ../common python run.py` | `docs/m0/raw/s09-run.json` (Laufzeit 1.234 s) |
| F5 mit verteilten Kunden | `uv run --project ../common python run_f5.py` | `docs/m0/raw/s09-f5.json` |
| Fehlalarme der Kandidatenprüfungen | `uv run --project ../common python run_clean.py` | `docs/m0/raw/s09-clean.json` |

**Verlauf.** Ein erster Hauptlauf zeigte denselben Stand, aber mit einem leeren F5-Fall: Im Generator lagen die Rechnungen eines Kunden zeitlich am Stück, so dass kein Kunde die Grenze kreuzte. Außerdem hielt die Zufallsaufteilung ohne Zeitspalte Gruppen nicht zusammen. Beides ist behoben (Schalter `spread_customers` im Generator, Gruppenaufteilung im Gerüst). Neu ist dazu die Mindestgröße des Holdouts. Der Hauptlauf oben lief mit dem endgültigen Gerüst; seine Rohdaten ersetzen die des ersten Laufs.

## Ergebnisse

| Fall | Erkannt durch | Ergebnis |
|---|---|---|
| F1 Zielkopie | Dominanz, abgeleitetes Ziel, trägt das Modell, Sprung 0,403 | erkannt |
| F2 Mahnstufe | Dominanz (0,988), trägt das Modell, Sprung 0,395 | erkannt |
| F3 Zeitleck (Kundenquote über alle Zeilen) | nur Sprung über Stufe 1: **0,177** (Schwelle 0,15) | erkannt, knapp |
| F4 Duplikate (15 %) | Duplikatprüfung (918 Zeilen) | erkannt |
| F5 Gruppenleck | verhindert durch Aufteilung: 382 bzw. 600 Kunden auf eine Seite gezwungen, 0 geteilte Kunden; Gegenprobe naive Aufteilung: 391 geteilte Kunden | verhindert |
| F2-Varianten (`stufe`, `level_b`, `kontakt_count`, `status_code`, `flag_3`, `klasse`, `wert_x`, `count_c`, `segment_k`, `score_2`) | Dominanz, trägt das Modell, Sprung 0,432–0,467 | **10/10** |
| Saubere Daten, Prüfungen 1–4 (5 Saaten) | — | 0 Fehlbefunde |
| Saubere Daten, Prüfungen 5–7, ehrliche Kandidaten (5 Saaten × 3 Verfahren) | — | 0 Fehlalarme; größter Sprung 0,069, größter Holdout-Abstand 0,081 (Schwelle 0,10), größte Permutationsabweichung 0,019 |

Schwelle F1–F5 vollständig und F2-Varianten ≥ 80 %: **bestanden.**

## Befunde

1. **F3 ist schwach abgesichert.** Vor der Suche schlägt keine Prüfung an (Spalte allein 0,853, Verlust ohne sie 0,19). Erkannt wird F3 nur am Kandidaten über den Sprung (0,177 gegen 0,15; sauber höchstens 0,069). Ein Kandidat, der das Leck verdünnt, käme darunter.
2. **Zeitschnitt plus Gruppen kann den Holdout leeren.** Bei über die Zeit verteilten Kunden blieben 11 Zeilen mit 2 positiven. Die neue Prüfung `holdout_too_small` hält das an. Ohne sie wäre ein Urteil auf 11 Zeilen gefallen.
3. **Holdout-Abstand nahe der Schwelle auf sauberen Daten** (0,081 gegen 0,10): Die Schwelle aus TM-03 ist für kleine Holdouts eng; Fehlalarme sind bei echten Daten zu erwarten.
4. Ungünstigster Fall vorausgesetzt (alle Spalten bestätigt): Die Bestätigung nach ML-07 kommt in der Praxis noch hinzu.

## Nachtrag (18.11.2026): F3 hing an Stufe 1 ohne Leck

Der erste Probelauf von S2 hat F3 durchgelassen (MP-S2, Befund; die Rohdatei dieses Laufs ist überschrieben). Ursache: In diesem Spike sah Stufe 1 nur die Grundspalten (`run.py`, `stage1_fold`), die Leckspalte nicht. Im Produkt sieht Stufe 1 dieselben Spalten wie der Kandidat, nutzt das Leck ebenso, und der Sprung bleibt aus. **Die Erkennung von F3 oben gilt also nur unter dieser günstigen Annahme.** Befund 1 ist damit schärfer: Ohne eigene Prüfung wird F3 nicht erkannt.

Die in ADR 0008 vorgesehene Prüfung 2b ist jetzt im Spike-Gerüst gebaut (`harness.unit_target_rate`): eine Spalte, die in mindestens 95 % der Einheiten konstant ist und mit der Zielquote der Einheit im Trainingsanteil nach Spearman über 0,90 korreliert. Sie läuft vor der Suche.

`cd spikes/s09-traps && uv run --project ../common python run_unit_rate.py` → `raw/s09-unit-rate.jsonl`: 40 erzeugte Sätze (10 sauber, 10 mit verteilten Kunden, 10 mit F3, 10 mit F3 und verteilten Kunden). **20 von 20 F3 erkannt** (Korrelation 1,0 bzw. 0,93 bis 0,94), **0 Fehlalarme in 20 sauberen Sätzen.** Die Hauptläufe oben sind nicht wiederholt. Gemessen ist nur die neue Prüfung allein.

## Entscheidung

ADR 0008 (Proposed): Gerüst wie im Spike; zusätzliche Prüfung für Spalten, die je Einheit konstant sind und mit der Zielquote der Einheit gehen (gegen F3); Mindestgröße des Holdouts als Halt.
