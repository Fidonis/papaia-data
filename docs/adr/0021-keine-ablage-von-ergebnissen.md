---
adr: 0021
title: Keine Ablage von Ergebnissen
status: Accepted
date: 2026-11-22
deciders:
  - WilhelmSebastian
tags:
  - architecture
  - security
  - operations
supersedes: [0005, 0009]
superseded_by: null
---

# 0021. Keine Ablage von Ergebnissen

## Kontext

ADR 0005 ließ Dashboards aus vorverdichteten Tabellen lesen (S3), ADR 0009 sicherte einen wachsenden Lake als „append-only“ (S12). Beides setzt voraus, dass Data Daten der Quellen dauerhaft hält. Ein Bestand, der mit einer Dienst-Identität entsteht und von mehreren Personen gelesen wird, ist genau der Weg, auf dem Rechte über Personen hinweg auslaufen (DAT-07). Dashboards entstehen im ersten Release in Studio (ADR 0022).

## Entscheidung

- Ergebniszeilen leben nur für die Dauer einer Anfrage im Arbeitsspeicher. Es gibt keinen Ergebnis-Cache, keinen Abzug, keine Vorverdichtung und keine Datensatzdatei.
- Persistiert werden nur Definitionen mit Versionen, Prüfstatus, Vorhaben, Nachweis-Metadaten ohne Ergebniszeilen, Verwendungen und Audit, in der Datenbank von Data. Die Stichprobe eines Nachweises wird beim Öffnen frisch mit dem Token der betrachtenden Person geholt.
- Getauschte Token liegen höchstens kurz im Arbeitsspeicher und nur je Person und Audience, nie über Personen hinweg.
- Gesichert wird nur die Datenbank von Data über den Sicherungsweg der Plattform; ein Sonderweg für anhängende Volumes entfällt.

## Folgen

- **Positiv**: Kein Rechteleck über einen Bestand; Sicherung und Wiederherstellung sind klein und ohne Wartungsfenster.
- **Negativ**: Jede Anzeige fragt die Quelle erneut; die Last der Quelle begrenzen Grenzen je Quelle und Person (DAT-22), nicht ein Cache. Die Messwerte von S3 und S12 sind für dieses Release ohne Bedeutung.

## Verworfene Alternativen

- **Vorverdichtete Tabellen (ADR 0005)** — Ergebnisablage über Personen hinweg; Dashboards gehören nach Studio.
- **Lake mit „append-only“-Sicherung (ADR 0009)** — ohne Abzüge gibt es keinen Lake.

## Bezüge

- DAT-04, DAT-07, DAT-22, DAT-33; abgelöst: ADR 0005, ADR 0009; MP-S3, MP-S12.
