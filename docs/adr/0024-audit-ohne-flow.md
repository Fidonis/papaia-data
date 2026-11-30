---
adr: 0024
title: Audit ohne Flow
status: Accepted
date: 2026-11-22
deciders:
  - WilhelmSebastian
tags:
  - security
  - governance
supersedes: null
superseded_by: null
---

# 0024. Audit ohne Flow

## Kontext

Das Heft legte Freigaben, Verbindungen, Rollen und Not-Aus in die Governance-Kette von Flow (SE-33) und das Zugriffsprotokoll in Flow-nahe Strukturen (SE-34). Im ersten Release ist Flow keine Voraussetzung (ADR 0023); trotzdem muss jede Abfrage an eine Quelle und jedes Schreiben nachvollziehbar sein (DAT-25).

## Entscheidung

- Data schreibt ein eigenes Audit in seine Datenbank: einen Eintrag je Abfrage an eine Quelle, je Schreiben, je Statuswechsel, je Definitionsänderung, je Übergabe und je Verwaltungsaktion, auch bei Ablehnung.
- Felder: Zeit, Person, Herkunft (Oberfläche, Studio, Chat), Aktion, Objekt mit Version, Quelle und Fähigkeit, Ergebnis mit Fehlercode, Zeilenzahl, Dauer, Korrelationskennung. Ergebniszeilen, Zellinhalte, Prompts und Token-Werte stehen nie im Audit.
- Das Ereignisformat ist das gemeinsame Audit-Format der Plattform; Data reicht die Einträge zusätzlich an die Audit-Sammelstelle des Kerns weiter, wenn sie vorhanden ist. Fehlt sie, bleibt das Audit in Data vollständig.
- Lesen darf das Audit nur die Verwalterrolle; Personen sehen im persönlichen Bereich eine Zusammenfassung ihrer eigenen Einträge (DAT-37).

## Folgen

- **Positiv**: Nachvollziehbarkeit ohne Laufzeitabhängigkeit; Freigaben ersetzt der Prüfstatus mit Vier-Augen-Prinzip in Data.
- **Negativ**: Keine kryptografische Kette wie in Flow; die Unveränderlichkeit stützt sich auf Datenbankrechte und die Sammelstelle des Kerns.

## Verworfene Alternativen

- **Governance-Kette von Flow (SE-33)** — macht Flow zur Voraussetzung.

## Bezüge

- DAT-03, DAT-25, DAT-37; ADR 0023.
