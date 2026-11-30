---
adr: 0007
title: Geschlossene Diagramm-Teilmenge, Prüfung auf dem Server, Rendern mit Interpreter
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - charts
  - security
  - spike
supersedes: null
superseded_by: null
---

# 0007. Geschlossene Diagramm-Teilmenge, Prüfung auf dem Server, Rendern mit Interpreter

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Diagramme rendert Studio; Data übergibt nur einen Diagrammvorschlag aus geschlossener Liste (ADR 0022). Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

E7 verlangt eine geprüfte Teilmenge der Diagrammgrammatik, Daten vom Server, keine externen Adressen. Spike S5 (MP-S5) zeigt: Mit dem Ausdrucks-Interpreter rendern alle neun Diagrammarten in Chrome unter einer Policy ohne `unsafe-eval` und ohne `unsafe-inline`. Ohne Interpreter blockiert die Policy. Eine Negativsammlung von 64 Spezifikationen wird vollständig abgewiesen. Ob lokale Modelle die Teilmenge treffen, ist nicht gemessen.

## Entscheidung

- Die Teilmenge ist ein JSON Schema mit geschlossenen Objekten (`additionalProperties: false`) und Positivlisten für Marken, Kanäle, Aggregate, Zeiteinheiten und Farbschemata. Nicht enthalten: Daten, Adressen, Ausdrücke, Parameter, Signale, zusammengesetzte Ansichten, Bild-, Text- und Geo-Marken.
- Geprüft wird auf dem Server vor dem Speichern und vor jeder Auslieferung. Danach hängt der Server die Daten als eingebettete Werte an und übersetzt in die Renderer-Spezifikation.
- Die Konsole rendert nur mit Ausdrucks-Interpreter, auf Canvas, unter `script-src 'self'` ohne `unsafe-eval`.
- Die Negativsammlung wird Teil von `tests/` (Abnahmetest AR-18) und wächst mit jedem Fund.

## Folgen

- **Positiv**: Kein Pfad von einer Modellausgabe zu ausführbarem Code oder zu einer Adresse im Browser.
- **Negativ**: Zusammengesetzte Ansichten (z. B. Linie über Balken) fehlen in 1.0; die Teilmenge ist bei Bedarf schrittweise zu erweitern, je Erweiterung mit neuen Negativfällen. Ob Modelle 95 % treffen, ist offen; Rückfallstufe „feste Diagrammarten mit Parametern“ bleibt verfügbar.

## Verworfene Alternativen

- **Prüfung in der Konsole** — der übliche Prüfer erzeugt Code aus dem Schema und verträgt die Policy nicht; die Prüfung gehört ohnehin auf den Server.
- **SVG-Ausgabe** — braucht `style`-Attribute und damit eine weichere Policy.

## Bezüge

- MP-S5; E7, AR-18, SE-Anforderungen zur Policy der Konsole.
