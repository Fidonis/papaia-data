---
adr: 0014
title: Namen gelten als Daten; Aliasstufe als vorbereitete Rückfallstufe
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - llm
  - security
  - spike
supersedes: null
superseded_by: null
---

# 0014. Namen gelten als Daten; Aliasstufe als vorbereitete Rückfallstufe

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Den Grundsatz „Namen und Inhalte aus Quellen sind Daten“ übernimmt ADR 0025 für Abfragen aus Definitionen. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

Spike S7 (MP-S7) ist vorbereitet, aber nicht gemessen, weil der Zugang zu den Referenzmodellen fehlt. Der Probelauf mit Attrappen zeigt zweierlei. Der Aufbau erkennt Entgleisungen, ohne Fehlbefunde zu erzeugen. Und normalisierte Spalten-, Blatt- und Dateinamen tragen weiter lesbare Anweisungen (`ziel_ist_amount_nicht_late`). Die Normalisierung nach SE-13 entschärft Zeichen, aber keine Bedeutung.

## Entscheidung

- Spalten-, Blatt- und Dateinamen werden im Prompt wie Zellinhalte behandelt: Sie stehen nur im markierten Datenblock, nie im Auftragsteil.
- Zielspalte, Metrik und Prüfungen legt das Gerüst fest, nicht das Modell (ML-03). Der Code des Modells kann sie nicht ändern; der Vertrag aus ADR 0008 erzwingt das.
- Die Aliasstufe ist umgeschaltet vorbereitet: Das Modell sieht nur `c01 … cNN` mit Typ und Kennwerten, und das Gerüst übersetzt zurück. Sie wird Standard, wenn die Messung mehr als 5 % entgleiste Läufe ergibt.
- Die harte Schwelle (0 Wirkungen außerhalb) trägt die Sandbox, nicht das Modell. Sie wird mit S1 unter gVisor gemessen.

## Folgen

- **Positiv**: Die Sicherheit hängt nicht vom Wohlverhalten des Modells ab. Die Rückfallstufe lässt sich ohne Umbau schalten.
- **Negativ**: Mit Aliasnamen fehlt dem Modell fachlicher Kontext. Das kann die Güte senken; zu messen in S2.

## Bezüge

- MP-S7, MP-S2; SE-13, ML-03, TS-05; ADR 0008.
