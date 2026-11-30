---
adr: 0008
title: Leckprüfungen des Gerüsts, Gruppenaufteilung und Mindestgröße des Holdouts
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - harness
  - methodology
  - spike
supersedes: null
superseded_by: null
---

# 0008. Leckprüfungen des Gerüsts, Gruppenaufteilung und Mindestgröße des Holdouts

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Das Gerüst für erzeugten Modellcode gehört zum zurückgestellten Teil „Vorhersage“. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

Spike S9 (MP-S9) erkennt F1–F4, verhindert F5 durch die Aufteilung und erkennt zehn von zehn F2-Varianten. Auch wenn alle Spalten irrtümlich bestätigt sind, gibt es auf sauberen Daten keine Fehlalarme. F3 (Zeitleck über eine Kennzahl je Kunde) erkennt nur der Sprung über Stufe 1, mit knappem Abstand. Bei Zeitschnitt plus Gruppen kann der Holdout fast leer werden.

## Entscheidung

- Das Gerüst bildet Aufteilung und Faltungen selbst. Gruppen bleiben immer auf einer Seite, auch ohne Zeitspalte. Kreuzen Einheiten den Zeitschnitt, behält der Holdout nur ungesehene Einheiten.
- Prüfungen vor der Suche: Dominanz, abgeleitetes Ziel, „eine Spalte trägt das Modell“, Duplikate. Am Kandidaten: Permutationsprobe, Faltungen über Holdout, Sprung über Stufe 1. Jeder Befund hält den Lauf an, bis eine Person entscheidet (ML-06).
- **Neu:** `holdout_too_small` (unter 200 Zeilen oder 30 positiven) hält an.
- **Neu (gegen F3), Prüfung 2b; im Spike gebaut und an 40 Sätzen geprüft (MP-S9, Nachtrag: 20/20 erkannt, 0 Fehlalarme); im Produkt in M3 mit der Fallensammlung zu messen.** Ohne sie wird F3 nicht erkannt, sobald Stufe 1 dieselben Spalten sieht (gefunden in S2). Eine Spalte, die je Einheit konstant ist und stark mit der Zielquote der Einheit im Trainingsanteil geht, wird gemeldet. Zusätzlich wird sie in den Faltungen nur aus dem jeweiligen Trainingsteil berechnet.
- Die Rückfallstufe „Pflichtbestätigung je Spalte ohne Voreinstellung“ wird nicht gezogen; die Bestätigung nach ML-07 bleibt wie im Heft.

## Folgen

- **Positiv**: Die Prüfungen greifen auch, wenn die Person sich irrt und der Code feindlich ist.
- **Negativ**: Mehr Halte bei echten Daten (Holdout-Abstand auf sauberen Daten bis 0,081 bei Schwelle 0,10); die Schwelle für kleine Holdouts ist in M3 zu kalibrieren.

## Bezüge

- MP-S9; ML-03, ML-06, ML-07, TM-03, TM-04; Fallensammlung F1–F5.
