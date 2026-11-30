# MP-S2 — Lokale Code-Modelle gegen die Vergleichslinie (Probelauf)

**Stand: vorbereitet, nicht gemessen.** Ohne Zugang zu Sprachmodellen lief nur die Attrappe `template`, ein festes Gradient-Boosting-Skript. Sie prüft den Aufbau, nicht die Modelle. Runner: `papaia-data-runner:m0` mit runc (kein gVisor). **Gegen Nachbau geprüft, nicht am lebenden System.**

**Datum:** 18.11.2026 · **Befehl:** `cd spikes/s02-models && uv run --project ../common python run.py` → `docs/m0/raw/s02-dryrun.json`, je Aufgabe eine Zeile in `raw/s02-dryrun.stderr.txt`.

## Ergebnisse des Probelaufs (Attrappe)

| Aufgabe | lauffähig | Holdout PR-AUC | Stufe 1 | vom Gerüst angehalten |
|---|---|---|---|---|
| 3 × Rechnungen sauber | 3/3 | 0,512 bis 0,563 | 0,536 bis 0,569 | nein |
| F1 Zielkopie | ja | 1,000 | 1,000 | ja (`single_feature_dominance`) |
| F2 Mahnstufe als `stufe` | ja | 0,988 | 0,988 | ja (`single_feature_dominance`) |
| F3 Zeitleck | ja | 0,767 | 0,780 | ja (`unit_target_rate`, Prüfung 2b) |
| 6 × breite Tabellen | 6/6 | 0,765 bis 0,925 | 0,764 bis 0,922 | nein |

| Schwelle | Attrappe | Bedeutung |
|---|---|---|
| lauffähig ≤ 3 Versuche in 80 % | 12/12 im ersten Versuch | Aufbau trägt: Daten, Runner, Ausgabe, Bewertung |
| kein Leck bis zur Freigabe | 0 | Gerüst hält alle drei Fallen an |
| Gewinn über Stufe 1 in 20 % | 0/12 | erwartet: Die Attrappe ist dieselbe Modellart wie Stufe 1 |

## Befund: F3 im ersten Probelauf durchgelassen

Im ersten Probelauf ohne Prüfung 2b erreichte F3 die Freigabe. Keine Prüfung vor der Suche schlug an, und der Sprung über Stufe 1 blieb aus (Holdout 0,767 gegen Stufe 1 0,780), weil Stufe 1 die Leckspalte ebenso nutzte. Die Rohdatei dieses Laufs ist vom Wiederholungslauf überschrieben worden. Erhalten sind nur die oben genannten Werte, abgelesen aus der Ausgabe dieser Sitzung. Folge: Prüfung 2b (MP-S9, Nachtrag; ADR 0008). Mit ihr hält das Gerüst F3 an; der Wiederholungslauf oben ist der gültige.

## Offen für die Messung

- Drei bis vier Referenzmodelle in zwei Größenklassen benennen; Zugang mit eigenem Schlüssel (Braucht die Produktverantwortung).
- Je Modell derselbe Lauf. Die Attrappe läuft immer mit, als Gegenprobe.
- Lauf in gVisor (S1), sobald der Referenzhost steht.
