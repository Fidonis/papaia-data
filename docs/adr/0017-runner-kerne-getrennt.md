---
adr: 0017
title: Runner auf eigenen Kernen, Parallelität vorsichtig, Wanduhr von außen
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - sandbox
  - operations
  - spike
supersedes: null
superseded_by: null
---

# 0017. Runner auf eigenen Kernen, Parallelität vorsichtig, Wanduhr von außen

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Ohne Runner entfällt die Kerntrennung. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

S13 ist vorbereitet, aber nicht gemessen (MP-S13). Im Probelauf auf Docker Desktop stieg die Chat-Latenz bei zwei Runnern der Klasse M um 82 %, mit getrennten Kernen um 32 %, mit getrennten Kernen und einem Runner gar nicht. Speicherabbrüche außerhalb der Runner gab es nicht. Feindliche Lasten endeten nur, wenn die Wanduhr von außen griff.

## Entscheidung

- Der Starter legt Runner auf einen eigenen Kernbereich (`cpuset`), getrennt von Chat, LocalAI und den Diensten. Der Bereich ist Betriebseinstellung je Host. Unter gVisor ist das Pflicht und keine Rückfallstufe. Im Vorlauf mit gVisor stieg die Chat-Latenz ohne Trennung um 224 %, mit Trennung um 1 bis 18 % (MP-S13, Nachtrag).
- Bis zur Messung am Referenzhost gilt höchstens ein Runner gleichzeitig, auch in den Klassen M und L. Die Parallelität aus Heft 13.3 wird erst freigegeben, wenn NF-04 dort mit ihr hält.
- Die Wanduhr setzt der Starter von außen durch (ADR 0013), Speicher-, Prozess- und Plattengrenzen setzt die Laufzeit.
- Ab Klasse M bleibt der eigene Knoten für Runner die nächste Rückfallstufe.

## Folgen

- **Positiv**: Der Chat bleibt im Probelauf unberührt.
- **Negativ**: Weniger Durchsatz; die Klassen M und L warten länger (S11: Wartezeit p95 schon bei einem Platz rund 10 s).

## Bezüge

- MP-S13, MP-S11; NF-04; Heft 13.3, 16.1; ADR 0013.
