# MP-S12 — Heiße Sicherung: Stillstand und Wiederherstellung

**Datum:** 18.11.2026 · **Rechner:** Entwicklungsrechner, Docker Desktop 29.2.1 (VM 16 CPU, 31 GiB, Platte der VM auf interner SSD) · PostgreSQL 18.3 · Nachbau des Sicherungswegs aus `papaia/tools/lib` (nur gelesen: Archiv je Volume als `tar czf` in einem Hilfscontainer, einhängende Container angehalten).

## Befehl und Rohdaten

`cd spikes/s12-backup && python3 run.py --sizes 10,100 --cycles 20 --control 5` → `docs/m0/raw/s12-run.json`, Verlauf `raw/s12-run.stderr.txt`.

**Gegen Nachbau geprüft, nicht am lebenden System:** Weg und Werkzeug sind dem Core nachgebaut, nicht `papaia-ctl backup` selbst. Der Katalog ist eine Tabelle mit wenigen hundert Zeilen, nicht die Moduldatenbank.

## Ergebnisse — Stillstand

| Lake | Weg | Stillstand Katalog | Archivzeit Lake | Stillstand Lake | NF-05 (≤ 30 s) |
|---|---|---|---|---|---|
| 8,99 GiB | heute: anhalten, gzip | 2,5 s | 244,7 s | **246,1 s** | verfehlt |
| 8,99 GiB | „append-only“ | 2,0 s | 10,1 s | 0 s | bestanden |
| 98,8 GiB | heute: anhalten, gzip | 2,7 s | 2.203,4 s | **2.204,7 s (36,7 min)** | verfehlt |
| 98,8 GiB | „append-only“ | 3,8 s | 113,5 s | **0 s** | bestanden |

Der heutige Weg wächst linear mit dem Lake (gzip einkernig, etwa 45 MiB/s auf nicht komprimierbaren Daten). Hochgerechnet auf 250 GB (Heft 13.4) stünde das Modul etwa 95 Minuten.

## Ergebnisse — Wiederherstellung

| Reihenfolge | Sicherungen | Katalogzeilen je Sicherung | echte Lücken | gemeldet | unentdeckt |
|---|---|---|---|---|---|
| Katalog vor Lake (vorgeschlagen) | 20, jede wiederhergestellt | 15 bis 669 | 0 | 0 | **0** |
| Lake vor Katalog (Kontrolle) | 5 | bis 954 | 48 | 48 | 0 |

Schwelle „20 Wiederherstellungen ohne unentdeckte Lücke“: **bestanden.**

## Einordnung

- In der Reihenfolge Katalog vor Lake entsteht keine Lücke: Die Dateien sind unveränderlich und entstehen vor ihrer Katalogzeile, und der Lake wird nach dem Katalog archiviert. Im Lake gibt es dann nur Waisen, also Dateien ohne Katalogzeile; sie sind harmlos und werden aufgeräumt.
- In der umgekehrten Reihenfolge entstehen Lücken. Die günstige Prüfung (Existenz und Größe) findet alle, weil der Schreiber nur vollständige Dateien umbenennt. Halbe Dateien kamen nicht vor (`tmp`-Dateien im Archiv werden nicht katalogisiert). „0 unentdeckt“ folgt hier aus dem Schreibmuster. Die günstige Prüfung reicht nur, solange dieses Muster gilt; die Prüfung nach der Wiederherstellung sollte deshalb stichprobenweise neu hashen.
- Der Katalog wurde für sein Archiv angehalten (2 bis 4 s). Bei der echten Moduldatenbank wächst das mit ihrer Größe. Gemessen ist hier nur ein kleiner Katalog.
- Der Schreiber ist gedrosselt (4 MiB je etwa 0,25 s). Höhere Last ändert am Ergebnis „append-only“ nichts, erzeugt aber mehr Waisen.

## Entscheidung

Rückfallstufe gezogen: ADR 0009; Vorschlag an den Core `docs/upstream/papaia/0001-append-only-volume-label.md`.
