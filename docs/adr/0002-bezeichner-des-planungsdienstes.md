---
adr: 0002
title: Bezeichner des Planungsdienstes und herstellerneutrale Sprache
status: Deferred
date: 2026-11-17
deciders:
  - WilhelmSebastian
tags:
  - naming
  - governance
supersedes: null
superseded_by: null
---

# 0002. Bezeichner des Planungsdienstes und herstellerneutrale Sprache

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Im ersten Release gibt es keinen Planungsdienst; das Sprachmodell schlägt nur eine vorhandene Kennzahl vor. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

Das Heft nennt in 10.1 den Dienst, der als einziger ein Sprachmodell ruft, und in 10.2 seine Schleife mit Gattungsbezeichnungen, die nicht sagen, was der Dienst tut. Bezeichner, Kommentare und Doku des Moduls benennen Dienste nach ihrer Aufgabe und in herstellerneutraler Sprache. Der Garantiesatz ist davon nicht berührt.

## Entscheidung

- Der Dienst heißt in allen technischen Bezeichnern `data-planner`, das Python-Modul `planner`, die Schleife im Code `planning loop`. Im deutschen Fließtext heißt er „Planungsdienst“, die Schleife „Planungsschleife“.
- Alle Grenzen aus Heft 10.1 und E3 gelten unverändert für `data-planner`: Netz nur zu LiteLLM, keine Zugangsdaten, kein Dateizugriff, kein Werkzeug außer der Übergabe an die Sandbox.
- Das Glossar (`docs/glossary.md`) führt die Zuordnung zum Heft.

## Folgen

- **Positiv**: Die Bezeichner sagen, was der Dienst tut.
- **Negativ**: Bezeichner weichen vom Heft ab; Anforderungen, die den Dienst nennen (AR-13, SE-12), werden über das Glossar zugeordnet.

## Verworfene Alternativen

- **Bezeichner des Hefts übernehmen** — sie beschreiben die Aufgabe des Dienstes nicht.

## Bezüge

- Heft 10.1, 10.2, E3; AR-13, SE-12.
