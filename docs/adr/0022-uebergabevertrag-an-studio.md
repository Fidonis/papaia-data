---
adr: 0022
title: Übergabevertrag an Studio
status: Accepted
date: 2026-11-22
deciders:
  - WilhelmSebastian
tags:
  - architecture
  - integration
supersedes: [0004]
superseded_by: null
---

# 0022. Übergabevertrag an Studio

## Kontext

ADR 0004 sah schmale Schnittstellen zu Flow (Geheimnis, Ausgang, Freigabe, Protokoll) und Studio mit Nachbauten für Tests vor. Im ersten Release ist Flow keine Voraussetzung mehr (ADR 0023, ADR 0024), und Dashboards baut und rendert Studio. Zwischen Data und Studio gab es bisher keinen Vertrag; ohne ihn müsste Studio eine zweite Abfragedefinition halten oder Daten kopieren.

## Entscheidung

- Data übergibt eine bestätigte Auswertung als versioniertes Übergabeobjekt mit eigener Schemakennung. Es enthält Kennung und Version von Auswertung, Datensatz und Kennzahlen, Dimensionen, Filter mit Kennzeichnung, welche der Betrachter ändern darf, einen Diagrammvorschlag je Kennzahl aus geschlossener Liste, Titel, Datenklasse, Prüfstatus, verantwortliche Person, Rücksprungadresse zum Nachweis und Abrufadresse.
- Das Übergabeobjekt enthält keine Ergebniszeilen und keine Zugangsdaten.
- Studio holt Zahlen ausschließlich über „Kennzahl abfragen“ von Data mit einem auf die Audience von Data getauschten Token der betrachtenden Person; Data rechnet mit dieser Identität in der Quelle. Studio speichert keine Ergebnisse und hält keine eigene Abfragedefinition.
- Ein Dashboard bleibt an die übergebene Version gebunden. Eine neue Version erscheint als Hinweis, nicht als stille Änderung; Prüfstatus und Datenklasse reisen mit, Studio meldet Verwendungen zurück.
- Das Schema des Übergabeobjekts gehört Data und wird in beiden Repositories gegen dieselbe Fassung geprüft.

## Folgen

- **Positiv**: Eine Definition für Dashboard, Ablauf und Chat; kein Medienbruch und keine Datenkopie zwischen Data und Studio.
- **Negativ**: Data ist ohne die Annahme des Objekts in Studio nicht abnehmbar. Nachbauten der Schnittstellen zu Flow entfallen.

## Verworfene Alternativen

- **Schmale Schnittstellen zu Flow und Studio mit Nachbau (ADR 0004)** — die Gegenstände auf der Flow-Seite (Geheimnis, Ausgang, Freigabe, Kette) kommen im ersten Release nicht vor.
- **Dashboard-Objekt mit eingebetteten Ergebnissen** — Ergebnisablage über Personen hinweg (ADR 0021).

## Bezüge

- DAT-17 bis DAT-20, DAT-24; abgelöst: ADR 0004; ADR 0021, ADR 0023.
