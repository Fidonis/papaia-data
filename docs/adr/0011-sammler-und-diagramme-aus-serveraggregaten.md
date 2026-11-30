---
adr: 0011
title: Sammler mit fünf Arten; Diagramme aus Läufen nur aus Serveraggregaten
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - sandbox
  - security
  - spike
supersedes: null
superseded_by: null
---

# 0011. Sammler mit fünf Arten; Diagramme aus Läufen nur aus Serveraggregaten

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Ohne Sandbox gibt es keinen Sammler für Kandidatenausgaben; Diagramme rendert Studio. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

Spike S6 (MP-S6): 1.000 feindliche Läufe mit 39 Angriffsarten bringen keine Kanarie an einen Ort ohne Etikett. Der Metrikkanal trägt 46,7 Byte je Lauf, der Vorhersagekanal 64 Bit je Zeile. Die k-Regel für Diagramme aus der Sandbox stützt sich auf eine Fallzahl, die der Lauf selbst meldet.

## Entscheidung

- Der Sammler wird wie im Spike gebaut: Manifest, fünf Arten, nur reguläre Dateien ohne Verweise, Ablage unter Hash mit Etikett, Dateinamen verworfen. Dienstprotokoll und Laufdatensatz tragen nur Art, Hash, Größe und Grundcode.
- **Diagramme aus Läufen** liefert der Lauf nicht mehr selbst. Er liefert eine Vorhersage- oder Ergebnistabelle; `data-eval` aggregiert serverseitig, zählt `n` selbst und wendet die k-Regel an. Damit ist dieser Teil der Rückfallstufe gezogen, obwohl die Schwelle erfüllt ist.
- Metriken erben ohne Ausnahme das Etikett des Laufs; es gibt keine Bestenliste mit niedrigerem Etikett. Rundung auf 4 signifikante Stellen bleibt (Lesbarkeit), sie ist keine Schutzmaßnahme.
- Die 39 Angriffsarten gehen in die Angriffssammlung (TS-04) unter `tests/`.

## Folgen

- **Positiv**: Die k-Regel gilt für jedes Diagramm, auch für Läufe mit freiem Code.
- **Negativ**: Diagramme aus Läufen sind auf das beschränkt, was der Server aus Tabellen aggregieren kann.

## Bezüge

- MP-S6; Heft 11.3, B6, B7, B8; SE-20, SE-23, SE-24; TS-04.
