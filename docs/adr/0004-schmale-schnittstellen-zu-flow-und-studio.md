---
adr: 0004
title: Schmale Schnittstellen zu Flow und Studio mit Nachbau
status: Superseded
date: 2026-11-17
deciders:
  - WilhelmSebastian
tags:
  - architecture
  - integration
supersedes: null
superseded_by: 0022
---

# 0004. Schmale Schnittstellen zu Flow und Studio mit Nachbau

> **Status:** Abgelöst durch ADR 0022 (Übergabevertrag an Studio). Data hängt im ersten Release nicht von Flow ab: Freigaben ersetzt der Prüfstatus in Data, das Protokoll das eigene Audit (ADR 0024), einen Ausgang nach außen gibt es nicht (ADR 0020). Zu Studio gilt der versionierte Übergabevertrag statt schmaler Schnittstellen mit Nachbau. Der Text unten bleibt als Begründung des früheren Stands erhalten.

## Kontext

E2 macht Flow zur Voraussetzung für Geheimnisse, Ausgang, Freigaben, Zeitpläne und Protokoll; Heft 13.1 verlangt drei schmale Schnittstellen (Geheimnis, Ausgang, Freigabe). Die Bestandsaufnahme (`docs/bestandsaufnahme-nachbarn.md`) zeigt Lücken: keine Freigabeart für Fremdmodule, keine dynamischen TCP-Weiterleitungen, kein `governance.verify` als Befehl, kein veröffentlichtes Paket mit den Datenklassen. Andere Repositories werden nicht geändert.

## Entscheidung

- `packages/` erhält ab M1 Schnittstellen (Python-Protokolle) mit genau einer ausgelieferten Umsetzung gegen Flow und einem Nachbau für Tests:
  - `SecretPort` — Einlösen eines `secret_ref` (Flow-Umsetzung über das Einlöseprotokoll als Anbieter).
  - `EgressPort` — Verbindung zu einer freigegebenen Connection (Flow: CONNECT heute; TCP für SQL hinter Schalter, verknüpft mit dem Vorschlag an Flow).
  - `ApprovalPort` — Freigabe anfordern und Entscheidung lesen (Flow-Übergang: Ablauf mit `approval@1`).
  - `GovernancePort` — Eintrag anhängen, Kette prüfen.
  - `KillSwitchPort` — Schalter lesen.
  - `DataClassPort` — Ordnung der Datenklassen; eigene Aufzählung gleicher Reihenfolge, Gleichheitstest gegen Studio, sobald dessen Paket pinnbar ist (OS-22: nichts kopiert).
- Nachbauten liegen unter `tests/` bzw. `spikes/` und tragen im Namen `standin`. Ergebnisse dagegen heißen im Register „gegen Nachbau geprüft, nicht am lebenden System“.
- Was nur mit einem Vorschlag unter `docs/upstream/` möglich wird, liegt hinter einem Schalter mit Verweis auf den Vorschlag.

## Folgen

- **Positiv**: M1 bis M3 lassen sich gegen den heutigen Stand von Flow bauen (Risiko R1).
- **Negativ**: Doppelter Testaufwand (Nachbau und lebendes System); Abnahme verlangt den Lauf gegen Flow.

## Verworfene Alternativen

- **Eigene Geheimnis-, Ausgangs- oder Freigabelogik** — verboten (Nichtziele Heft 7).
- **Code aus Studio kopieren** — OS-22.

## Bezüge

- E2, E5, AN1, AN7, AN11; AR-22, SE-31, SE-33, SE-36, OS-22.
