---
adr: 0012
title: Rückschlusstest mit drei Angriffen als Bedingung jeder Herabstufung
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - privacy
  - security
  - spike
supersedes: null
superseded_by: null
---

# 0012. Rückschlusstest mit drei Angriffen als Bedingung jeder Herabstufung

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Herabstufungen von Modellklassen gehören zum zurückgestellten Teil „Vorhersage“. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

SE-06 erlaubt eine Herabstufung nur mit Rückschlusstest. Spike S8 (MP-S8): Ein Test mit drei Angriffen (Verlustschwelle, Schattenmodelle, Likelihood-Verhältnis offline mit 16 Schattenmodellen) läuft in höchstens 187 s. Die Schwelle AUC ≤ 0,60 halten regularisierte Modelle auf genug Daten (logistische Regression, Gradient Boosting bei 100.000 Zeilen). Random Forest und auswendig lernende Typen halten sie nicht.

## Entscheidung

- Die Herabstufung bleibt in 1.0; die Rückfallstufe „keine Herabstufung“ wird nicht gezogen.
- Vor jeder Herabstufung läuft der Test in der Sandbox mit allen drei Angriffen, mit gerundeten und ungerundeten Wahrscheinlichkeiten. Maßgeblich ist die höchste AUC. Über 0,60 ist die Herabstufung gesperrt, ohne Ausnahme durch Rollen.
- Schattenmodelle entstehen aus Daten derselben Version, die nicht im Training waren (Holdout und Restbestand). Reicht der Bestand nicht für einen Pool der doppelten Trainingsgröße, wird nicht herabgestuft.
- Auswendig lernende Typen bleiben unabhängig vom Test ausgeschlossen (SE-06).
- Der Bericht zeigt AUC je Angriff und den Hinweis, dass der Test keine Anonymität beweist.

## Folgen

- **Positiv**: Die Herabstufung ist an eine messbare, wiederholbare Bedingung gebunden.
- **Negativ**: Auf kleinen Tabellen wird kaum ein Modell herabstufbar sein; der Test kostet bis zu einigen Minuten Sandbox-Zeit. Klasse L ist nicht gemessen.

## Bezüge

- MP-S8; SE-06, SE-25, B9, Heft 11.5.
