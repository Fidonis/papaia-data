---
adr: 0015
title: Ampel und Vergleichssatz am selben Arbeitspunkt; fachliche Regel als Vergleich
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - report
  - ml
  - spike
supersedes: null
superseded_by: null
---

# 0015. Ampel und Vergleichssatz am selben Arbeitspunkt; fachliche Regel als Vergleich

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Ampel und Vergleichssatz für Modelle gehören zum zurückgestellten Teil „Vorhersage“. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

Spike S10 ist vorbereitet, aber nicht gemessen; es fehlen die Testpersonen. Beim Erzeugen der zehn Berichte (MP-S10) zeigte sich dreierlei. Ampel und Satz widersprachen sich, wenn sie auf verschiedenen Kennzahlen standen. Eine fachlich vernünftige Regel war auf den Generator-Daten nicht zu schlagen. Und das Warnzeichen „schwankend“ irrte in beide Richtungen.

## Entscheidung

- Ampel und Vergleichssatz rechnen mit denselben Zahlen: Modell und Regel geben gleich viele Warnungen, so viele, wie im Training Fälle vorkamen. Der Nutzer kann den Arbeitspunkt später über Kosten verschieben (Heft 9.2).
- Neben Stufe 0 enthält die Vergleichslinie eine einfache fachliche Regel aus der stärksten einzelnen Spalte, die zum Vorhersagezeitpunkt bekannt ist. Sie steht im Satz für Laien.
- „schwankend“ bleibt im Bericht, warnt aber erst nach einem Backtest mit rollierendem Ursprung und Mindestfällen je Abschnitt. Bis die Schwelle an Läufen mit bekannter Drift eingestellt ist, kann es die Ampel höchstens auf Gelb stellen, nicht auf Rot.
- Die Durchführung von S10 mit fünf Personen bleibt Bedingung für die Berichtsvorlage in 1.0.

## Folgen

- **Positiv**: Satz und Ampel widersprechen sich nicht. Ein Modell sieht nicht schon deshalb gut aus, weil es gegen eine triviale Regel antritt.
- **Negativ**: Je Aufgabe ist eine fachliche Regel mehr zu bauen. Die Bedeutung des Warnzeichens „schwankend“ ist noch nicht belegt.

## Bezüge

- MP-S10; F-F14, ML-12, AR-12; Heft 9.1 (8, 10), 9.2; ADR 0008.
