---
adr: 0001
title: Arbeitsspezifikation außerhalb der Versionierung
status: Accepted
date: 2026-11-17
deciders:
  - WilhelmSebastian
tags:
  - governance
supersedes: null
superseded_by: null
---

# 0001. Arbeitsspezifikation außerhalb der Versionierung

## Kontext

Das Lastenheft (Entwurf 0.1) und fünf Rollenpapiere enthalten interne Einschätzungen, rechtliche Einordnungen und Recherchen. Das Repository ist zur Veröffentlichung bestimmt (MIT). Eine Veröffentlichung der Entwürfe ließe sich nicht zurücknehmen. Die Schwestermodule verfahren ebenso.

## Entscheidung

- Lastenheft und Rollenpapiere liegen nicht im Repository.
- Versioniert werden die Arbeitsergebnisse unter `docs/spec/`: Anforderungsregister, `STATUS.md`, `ENTSCHEIDUNGEN.md`, Berichte. Sie nennen Anforderungen nur über ihre Kennungen und die Abschnitte des Hefts.
- Ob und in welcher Form das Heft veröffentlicht wird, entscheidet die Produktverantwortung.

## Folgen

- **Positiv**: Nichts Unumkehrbares wird veröffentlicht; das Heft bleibt unverändert.
- **Negativ**: Ein frischer Klon enthält das Heft nicht; Prüfende brauchen es getrennt.

## Verworfene Alternativen

- **Heft versionieren** — interne Einschätzungen ließen sich nach einer Veröffentlichung nicht mehr zurücknehmen.

## Bezüge

- Lastenheft, Entwurf 0.1.
