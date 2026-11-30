# MP-S8 — Rückschlusstest auf Mitgliedschaft

**Datum:** 18.11.2026 · **Rechner:** Entwicklungsrechner (macOS, arm64), 8 Threads für Wald-Verfahren · scikit-learn 1.9.1.

## Befehle und Rohdaten (in `spikes/s08-membership`)

| Lauf | Befehl | Rohdaten |
|---|---|---|
| 10.000 Mitglieder, alle Modelle | `uv run --project ../common python run.py` | `docs/m0/raw/s08-run.json` |
| 100.000 Mitglieder, Stufe 1 | `S8_MEMBERS=100000 S8_MODELS=logreg_C1,rf_200_d12,hgb_lr0.1,hgb_lr0.05_l63 uv run --project ../common python run.py` | `docs/m0/raw/s08-run-100k.json` |

## Ergebnisse

Höchste AUC über drei Angriffe (gerundet / ungerundet; der stärkste Angriff war fast immer `lr_offline`) und Laufzeit des Tests (Schattenmodelle und Angriffe, ohne Training des Zielmodells):

| Modell | 10.000: AUC | 10.000: Test | 100.000: AUC | 100.000: Test | Herabstufung erlaubt (≤ 0,60) |
|---|---|---|---|---|---|
| logreg_C1 | 0,513 / 0,513 | 0,9 s | 0,501 / 0,501 | 4,5 s | ja / ja |
| rf_200_d12 | 0,968 / 0,968 | 16,5 s | 0,867 / 0,869 | 187,0 s | nein / nein |
| hgb_lr0.1 | 0,699 / 0,700 | 25,2 s | 0,557 / 0,557 | 48,4 s | nein / ja |
| hgb_lr0.05_l63 | 0,731 / 0,731 | 54,1 s | 0,573 / 0,573 | 79,5 s | nein / ja |
| Gegenprobe rf voll | 0,997 / 0,997 | 21,2 s | — | — | nein |
| Gegenprobe 1-NN | 0,711 / 0,711 | 5,4 s | — | — | nein |

| Schwelle | Ergebnis |
|---|---|
| Laufzeit ≤ 10 min | **bestanden**, längster Test 187 s |
| AUC ≤ 0,60 | **je Modell**: bei 10.000 Zeilen 1 von 4 Stufe-1-Einstellungen, bei 100.000 Zeilen 3 von 4 |

## Befunde

1. Der Test unterscheidet: Auswendig lernende Gegenproben und übertrainierte Wälder liegen weit über 0,60, regularisierte Modelle auf genug Daten darunter.
2. Der Angriff mit Likelihood-Verhältnis ist deutlich stärker als die einfachen Angriffe (rf_200_d12 bei 100.000: 0,867 gegen 0,591). Ein Test nur mit Verlustschwelle würde Modelle durchlassen, die angreifbar sind.
3. Rundung auf zwei Stellen ändert die AUC kaum (höchstens 0,002). Sie ist keine Schutzmaßnahme gegen diesen Angriff.
4. Die Laufzeit wächst mit Zeilenzahl und Modellart. Wälder auf 100.000 Zeilen brauchen 187 s; bei Klasse L (größere Tabellen) ist die Grenze von 10 Minuten zu prüfen.
5. Synthetische Daten mit einfacher Struktur; echte Daten mit seltenen Ausprägungen sind angreifbarer. Der Test senkt das Risiko, beweist aber keine Anonymität (Heft 11.5).

## Entscheidung

ADR 0012 (Proposed).
