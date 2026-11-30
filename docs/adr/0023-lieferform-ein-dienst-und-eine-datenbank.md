---
adr: 0023
title: "Lieferform: ein Dienst und eine Datenbank"
status: Accepted
date: 2026-11-22
deciders:
  - WilhelmSebastian
tags:
  - architecture
  - operations
supersedes: null
superseded_by: null
---

# 0023. Lieferform: ein Dienst und eine Datenbank

## Kontext

Das Heft sah ein Core-Profil mit neun Diensten, getrennten Netzen und einer harten Abhängigkeit von Flow vor (AR-01, OP-01, OP-02). Der Grund dafür (Ausgang und Geheimnisse über Flow, Sandbox mit Starter) entfällt mit dem Zuschnitt des ersten Release (ADR 0019 bis ADR 0021).

## Entscheidung

- Data wird als zwei Container ausgeliefert: der Dienst `data` aus einem eigenen Image (Oberfläche, API, Vertragsschicht, Ausführung) und die Datenbank `data-db` (PostgreSQL, per Digest gepinnt) mit genau einem benannten Volume.
- Kein weiteres Volume, kein Objektspeicher, keine Warteschlange, kein Container mit Laufzeitzugriff.
- Data startet und besteht seine Kriterien ohne Flow und ohne Studio; beide sind Verbraucher von Data über den Vertrag, keine Startvoraussetzung.
- Verdrahtung, Rollen, Clients und Tauschrechte kommen aus den Vorlagen der Plattform, nicht aus dem Entwicklungs-Realm `data-dev`. Die Entwicklungsumgebung unter `deploy/compose/dev/` bleibt Entwicklerwerkzeug und wird nicht ausgeliefert.
- Härtung des Dienstes: kein Host-Port, kein root, Dateisystem nur lesend, keine Capabilities, `no-new-privileges`, Grenzen für Speicher und CPU.

## Folgen

- **Positiv**: Kleine Angriffsfläche und einfacher Betrieb; Installation, Update und Sicherung folgen dem Weg der Plattform.
- **Negativ**: Rechenintensive Funktionen (Modellbau, Abzüge) haben in dieser Form keinen Platz; sie brauchen eine eigene Entscheidung, wenn eine spätere Stufe sie freigibt.

## Verworfene Alternativen

- **Core-Profil mit neun Diensten und Flow als Voraussetzung (Heft 10.1, E1, E2)** — Gegenstände im ersten Release nicht vorhanden.

## Bezüge

- DAT-27, DAT-29, DAT-30, DAT-32, DAT-33; ADR 0019, ADR 0021.
