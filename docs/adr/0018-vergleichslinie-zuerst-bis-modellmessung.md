---
adr: 0018
title: Vergleichslinie zuerst; freier Modellcode erst nach Messung der Referenzmodelle
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - llm
  - ml
  - spike
supersedes: null
superseded_by: null
---

# 0018. Vergleichslinie zuerst; freier Modellcode erst nach Messung der Referenzmodelle

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Vergleichslinie und freier Modellcode gehören zum zurückgestellten Teil „Vorhersage“. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

S2 ist vorbereitet, aber nicht gemessen (MP-S2). Der Aufbau trägt: Die Attrappe lief in 12 von 12 Aufgaben, und das Gerüst hielt alle drei Fallen an, F3 allerdings erst mit Prüfung 2b. Ob lokale Modelle die Schwellen erreichen, ist offen.

## Entscheidung

- In M1 und M2 wird das Modul so gebaut, dass Stufe 0 und Stufe 1 ohne Sprachmodell ein vollständiges Ergebnis liefern (AR-12). Freier Modellcode kommt als Zusatz dazu, nicht als Voraussetzung.
- Stufe 1 sieht dieselben Spalten wie jeder Kandidat. Vergleiche mit einer schwächer ausgestatteten Stufe 1 gelten nicht (Lehre aus S9 und S2).
- Freier Code über lokale Modelle wird erst eingeschaltet, wenn S2 mit den Referenzmodellen gemessen ist und die Schwellen hält. Sonst gilt die Rückfallstufe: lokal nur Vergleichslinie, freier Code nur über ein freigegebenes externes Modell bis Klasse `internal` (AN8, Entscheidung der Produktverantwortung).
- `spikes/s02-models/run.py` bleibt der Messaufbau. Die Attrappe läuft jedes Mal als Gegenprobe mit.

## Folgen

- **Positiv**: Das Modul ist ohne Sprachmodell nützlich, und kein Zeitplan hängt an der Modellwahl.
- **Negativ**: Der erhoffte Gewinn gegenüber Stufe 1 ist unbelegt, bis gemessen ist.

## Bezüge

- MP-S2, MP-S9; AR-12, ML-03, ML-09; AN8; ADR 0008.
