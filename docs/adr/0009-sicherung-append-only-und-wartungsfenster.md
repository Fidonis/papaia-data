---
adr: 0009
title: Sicherung des Lake als „append-only“, bis dahin Wartungsfenster
status: Superseded
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - backup
  - operations
  - spike
supersedes: null
superseded_by: 0021
---

# 0009. Sicherung des Lake als „append-only“, bis dahin Wartungsfenster

> **Status:** Abgelöst durch ADR 0021 (Keine Ablage von Ergebnissen). Ohne Abzüge und ohne Lake genügt die Sicherung der Datenbank; der Sonderweg für anhängende Volumes entfällt. Der Text unten bleibt als Begründung des früheren Stands erhalten.

## Kontext

Spike S12 (MP-S12): Der heutige Sicherungsweg des Core (einhängende Container anhalten, `tar czf`) lässt das Modul bei 98,8 GiB Lake 36,7 Minuten stehen; NF-05 verlangt höchstens 30 Sekunden. Wird der Lake ohne Anhalten und ohne Kompression archiviert, steht nur der Katalog (3,8 s). In der Reihenfolge Katalog vor Lake ergaben 20 Wiederherstellungen keine Lücke.

## Entscheidung

- **Vorschlag an den Core:** Volume-Label „append-only“. Solche Volumes werden ohne Anhalten und ohne Kompression archiviert, nach allen anderen Volumes desselben Moduls. Dazu Haken vor und nach der Sicherung je Modul; der Stillstand je Volume steht im Sicherungsprotokoll.
- `data-lake` trägt das Label; `data-db` und `data-artifacts` werden wie bisher angehalten.
- Während einer Sicherung wird nichts aus dem Lake gelöscht; der Haken davor sperrt die Löschläufe (OP-17).
- Nach jeder Wiederherstellung: Prüfung aller Verweise (Existenz und Größe), Stichprobe mit neuem Hash, Haltezustand bis zur Freigabe (OP-18).
- **Bis der Core das Label hat:** Sicherung im Wartungsfenster; `papaia-ctl` zeigt die erwartete Dauer aus der Lake-Größe an.

## Folgen

- **Positiv**: Stillstand unabhängig von der Lake-Größe; keine Lücken bei der festen Reihenfolge.
- **Negativ**: Abhängigkeit vom Core; Archive des Lake sind unkomprimiert (Parquet ist ohnehin komprimiert). Bis dahin braucht der Betrieb ein Wartungsfenster.

## Bezüge

- MP-S12; NF-05, OP-15, OP-17, OP-18; Heft 13.4; R6.
