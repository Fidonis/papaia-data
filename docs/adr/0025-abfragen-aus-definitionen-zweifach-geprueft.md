---
adr: 0025
title: Abfragen aus Definitionen, zweifach geprüft
status: Accepted
date: 2026-11-22
deciders:
  - WilhelmSebastian
tags:
  - security
supersedes: null
superseded_by: null
---

# 0025. Abfragen aus Definitionen, zweifach geprüft

## Kontext

Ausgaben eines Sprachmodells sind nicht vertrauenswürdig, und Inhalte aus Quellen (Spalten-, Objekt- und Dokumentnamen, Zellinhalte) können wie Anweisungen aussehen. ADR 0014 hat für den zurückgestellten Modellbau festgehalten, dass Namen als Daten gelten. Im ersten Release führt Data keinen erzeugten Code und keine erzeugte Abfrage aus (DAT-21, DAT-23).

## Entscheidung

- Das Modell schlägt nie eine Abfrage vor. Es liefert höchstens einen Vorschlag aus Kennung einer vorhandenen Kennzahl und Dimension; ausgeführt wird erst nach Bestätigung durch die Person.
- Jede Abfrage entsteht in einem festen Übersetzer aus einer gespeicherten Definition und der strukturierten Auswahl der Person, als Syntaxbaum, nie durch Verkettung von Zeichenketten. Bezeichner kommen nur aus der Datensatzversion, Werte nur als getypte Literale.
- Vor dem Absenden prüft ein Wächter in einem eigenen Modul ohne Bezug zum Übersetzer den fertigen Text erneut gegen eine Positivliste: genau eine lesende Anweisung, nur Objekte des Datensatzes, keine Systemobjekte, Zeilengrenze gesetzt. Danach prüft die Quelle selbst.
- Schreibende Fähigkeiten ruft Data nur im Weg „Nachweisbericht ablegen“ auf.
- Grundsatz aus ADR 0014: Namen und Inhalte aus Quellen und Modellantworten sind Daten. Sie werden angezeigt, nie ausgeführt, und keine darin genannte Adresse wird abgerufen.
- Eine Negativsammlung verbotener Abfragen läuft in der CI.

## Folgen

- **Positiv**: Die Sicherheit hängt nicht vom Wohlverhalten des Modells ab; jede Abfrage ist aus der Definition herleitbar und im Nachweis sichtbar.
- **Negativ**: Keine freien Abfragen, keine Ausdrücke außerhalb der geschlossenen Aggregatliste; neue Abfrageformen brauchen eine Änderung von Übersetzer und Wächter.

## Verworfene Alternativen

- **Abfragen aus Sprache mit nachträglicher Prüfung** — erst nach Messung der Modelle; eine Prüfung allein hinter dem Modell ist eine Stufe zu wenig.
- **Eine gemeinsame Prüfung im Übersetzer** — ein Fehler im Übersetzer bliebe unentdeckt.

## Bezüge

- DAT-05, DAT-21, DAT-23; Grundsatz aus ADR 0014 (zurückgestellt).
