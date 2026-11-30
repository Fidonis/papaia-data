---
adr: 0005
title: Dashboards lesen vorverdichtete Tabellen
status: Superseded
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - performance
  - spike
supersedes: null
superseded_by: 0021
---

# 0005. Dashboards lesen vorverdichtete Tabellen

> **Status:** Abgelöst durch ADR 0021 (Keine Ablage von Ergebnissen). Data baut, speichert und rendert im ersten Release kein Dashboard; Dashboards entstehen in Studio. Vorverdichtete Tabellen wären eine Ergebnisablage über Personen hinweg. Der Text unten bleibt als Begründung des früheren Stands erhalten.

## Kontext

Spike S3 (MP-S3): 15 gleichzeitige Dashboard-Auswertungen direkt auf 50 Mio. Zeilen verfehlen das p95-Ziel knapp (3,32 s gegen 3 s) bei 4 GB Speichergrenze. Auf zwei Tagesaggregaten derselben Daten liegt p95 bei 0,16 s; die Aggregate entstehen in 2,2 s.

## Entscheidung

- Ein veröffentlichtes Dashboard (F-D2) liest aus vorverdichteten Tabellen, die bei jeder neuen Datensatzversion und nach Zeitplan neu entstehen (F-D3). Sie sind abgeleitete Datensätze mit eigenem Hash und erben das Etikett (E5); sie sind unveränderliche Parquet-Dateien wie jede Version (OP-15), keine DuckDB-Datei.
- Die Verdichtung trägt die Fallzahl `n` je Zelle mit, damit das k-Minimum auf der verdichteten Ebene greift (`sum(n) >= k`).
- Freie Erkundung durch Analysten (F-C2) darf weiterhin direkt auf der Version rechnen; dafür gilt kein p95-Ziel unter 15-facher Last.
- Teilstichproben mit Hinweis (zweite Rückfallstufe) werden nicht gebraucht.

## Folgen

- **Positiv**: Dashboards antworten weit unter dem Ziel; die Last hängt nicht mehr an der Größe der Version.
- **Negativ**: Speicherbedarf für Aggregate; Dimensionen eines Dashboards müssen beim Veröffentlichen feststehen; Drilldown unter die Aggregationsebene braucht eine eigene Abfrage.

## Verworfene Alternativen

- **Mehr Speicher je Auswertung** — die 4-GB-Grenze ist Vorgabe des Spikes.
- **Zwischenspeicher für Ergebnisse** — verboten über Personen hinweg (SE-04), weil Rechte beim Abruf geprüft werden.

## Bezüge

- MP-S3; AR-27, OP-15, SE-04, F-D1 bis F-D3.
