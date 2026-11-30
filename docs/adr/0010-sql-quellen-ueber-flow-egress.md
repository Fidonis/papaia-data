---
adr: 0010
title: SQL-Quellen über zielgebundene Weiterleitungen von flow-egress
status: Superseded
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - egress
  - ingest
  - spike
supersedes: null
superseded_by: 0020
---

# 0010. SQL-Quellen über zielgebundene Weiterleitungen von flow-egress

> **Status:** Abgelöst durch ADR 0020 (Quellen nur über den gemeinsamen Integrationsvertrag). Relationale Quellen erreicht Data nur als Katalogeintrag mit der Identität der Person; ein eigener SQL-Zugriff über Treiber und Weiterleitung entfällt. Der Text unten bleibt als Begründung des früheren Stands erhalten.

## Kontext

Das Modul liest SQL-Quellen nur über `flow-egress` (einziger Ausgang). Spike S14 (MP-S14) misst 1 GB Lesen: PostgreSQL über die Weiterleitung 1,09, MS SQL 0,98 des Direktdurchsatzes, TLS bis zur Quelle in allen Läufen. Der Engpass lag nicht in der Weiterleitung. Gemessen in einer lokalen VM, nicht über ein echtes Netz.

## Entscheidung

- `data-ingest` liest SQL-Quellen über eine zielgebundene TCP-Weiterleitung je freigegebener Verbindung und verlangt TLS bis zur Quelle (`sslmode=verify-full` bzw. erzwungene Verschlüsselung mit Zertifikatsprüfung). Klartext wird nicht angeboten.
- Rückfallstufe „Import in Scheiben außerhalb der Arbeitszeit“ wird nicht gezogen.
- Weiterleitungen müssen je Verbindung ohne Neustart entstehen. Das bietet Flow heute nur für HTTP `CONNECT`, nicht für TCP. Vorschlag an Flow in M1. Bis dahin arbeitet das Modul gegen einen lokalen Nachbau (ADR 0004, EgressPort).

## Folgen

- **Positiv**: Kein eigener Ausgang des Moduls; Protokollzeilen je Verbindung ohne Inhalte kommen von Flow.
- **Negativ**: Abhängigkeit von einer Erweiterung in Flow (dynamische TCP-Weiterleitungen); Durchsatz über echte Netze bleibt am Referenzsystem zu bestätigen.

## Bezüge

- MP-S14; ADR 0004; `docs/upstream/papaia-flow/0001-egress-forward-config-check.md`.
