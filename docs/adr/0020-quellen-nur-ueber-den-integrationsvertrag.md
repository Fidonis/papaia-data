---
adr: 0020
title: Quellen nur über den gemeinsamen Integrationsvertrag
status: Accepted
date: 2026-11-22
deciders:
  - WilhelmSebastian
tags:
  - architecture
  - integration
  - security
supersedes: [0010]
superseded_by: null
---

# 0020. Quellen nur über den gemeinsamen Integrationsvertrag

## Kontext

ADR 0010 sah vor, SQL-Quellen mit Treiber über zielgebundene Weiterleitungen von `flow-egress` zu lesen, mit Zugangsdaten im Geheimnisspeicher von Flow (SE-31, SE-36). Die Plattform beschreibt angebundene Systeme inzwischen als Katalogeinträge mit einem gemeinsamen Integrationsvertrag; für SQL Server gibt es einen Werkzeugserver, der die Rechte der Person in der Datenbank durchsetzt, Grenzen und ein eigenes Audit hat. Ein zweiter Zugriffsweg daneben wäre ein Nachbau mit eigener Dienst-Identität und eigenem Geheimnis (DAT-06, DAT-09).

## Entscheidung

- Data enthält keinen Konnektor, keinen Datenbanktreiber und keine handgepflegte Quellenliste. Welche Einträge und Fähigkeiten es gibt, liest Data aus dem Vertrag; ein Verwalter schaltet eine Fähigkeit als Quelle frei.
- Jede Quelle wird mit einem Token aufgerufen, das auf genau die Audience des Katalogeintrags getauscht wurde und die handelnde Person als Subjekt trägt. Data besitzt keine Identität mit Datenrechten in einer Quelle; Rechte setzt die Quelle durch.
- Data hält und löst kein Geheimnis einer Quelle ein. Eigene Geheimnisse von Data sind nur Betriebsgeheimnisse (Datenbank, OIDC-Client, Modellschlüssel) aus der Installation.
- Data öffnet keine Verbindung zu Adressen außerhalb der Plattformdienste; einen Ausgang über Flow gibt es nicht.
- Referenzquellen des ersten Release: Archiv (Paperless), Vektorsammlung (Qdrant), SQL Server über den vorhandenen Werkzeugserver.

## Folgen

- **Positiv**: Eine Rechteentscheidung an einer Stelle, der Quelle; kein Geheimnis und kein personenübergreifender Bestand in Data.
- **Negativ**: Data hängt am Vertrag und an den Werkzeugservern; was diese nicht anbieten (Massenabzug, Verknüpfung mehrerer Quellen), bietet Data nicht. Der Durchsatz von S14 ist für dieses Release ohne Bedeutung.

## Verworfene Alternativen

- **Weiterleitungen von `flow-egress` mit Treiber (ADR 0010)** — zweiter Weg neben dem Werkzeugserver, Geheimnis in Flow, Abzug mit Dienst-Identität.

## Bezüge

- DAT-06, DAT-09, DAT-10 bis DAT-12; abgelöst: ADR 0010; MP-S14.
