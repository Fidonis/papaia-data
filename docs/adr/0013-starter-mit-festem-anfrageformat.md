---
adr: 0013
title: Starter als einziger Halter des Laufzeit-Sockets, festes Anfrageformat
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - sandbox
  - security
  - spike
supersedes: null
superseded_by: null
---

# 0013. Starter als einziger Halter des Laufzeit-Sockets, festes Anfrageformat

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Ohne Ausführung erzeugten Codes gibt es keinen Starter und keine Sandbox. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

Spike S11 (MP-S11) hat einen Starter-Prototyp gebaut und mit runc auf Docker Desktop erprobt. Gemessen ist er nicht: Es gibt keinen Linux-Host mit gVisor. Im Probelauf wurden 30 von 30 manipulierten Anfragen abgewiesen, 1.000 Läufe liefen ohne Fehler, nach dem Lauf war kein Container übrig, und der Client hatte keinen Engine-Socket.

## Entscheidung

- Nur der Dienst `data-launcher` hält den Laufzeit-Socket. Er hat kein Netz, ein nur lesendes Wurzeldateisystem und keinen Datenzugriff. Er hört nur auf einem Unix-Socket in einem eigenen Volume, das allein `data-control` einhängt.
- Eine Anfrage hat genau vier Felder: `run_id` (UUID4), `class` (S, M oder L), `image` (Schlüssel aus einer Erlaubnisliste) und `slice` (SHA-256). Alles andere wird mit Grundcode abgewiesen. Muster werden nur mit `fullmatch` geprüft, und der Typ wird vor jedem Mengen- oder Wörterbuchzugriff geprüft.
- Die Host-Konfiguration der Runner steht fest im Starter: kein Netz, nur lesend, keine Capabilities, `no-new-privileges`, Nutzer 65534, Grenzen und Parallelität je Klasse nach Heft 13.3. Die Laufzeit (`runsc`) ist Betriebseinstellung, nicht Teil der Anfrage.
- Der Starter entfernt jeden Runner nach dem Lauf (`force`), auch bei Fehlern.
- Endgültig wird die Entscheidung erst mit der Messung am Referenzhost (S1, S11 mit `runsc`). Scheitert sie dort, gilt die Rückfallstufe: ein fester Pool mit Neustart je Lauf, sonst ein zweiter Daemon ohne root.

Nachtrag 18.11.2026 (MP-S1, Befund 4): Unter gVisor endet ein Lauf, der die Prozessgrenze erreicht, mit Exit-Code 2 durch einen Absturz des Sentry. Der Starter des Produkts ordnet Exit-Code 2 bei `runsc` der Meldung „Prozessgrenze erreicht“ zu und nicht „Fehler im Code“ (entschieden, nicht gebaut; der Prototyp meldet nur den Exit-Code). Unter gVisor lief der Starter im Vorlauf unverändert: 30/30 abgewiesen, 1.000/1.000 Läufe (MP-S11, Nachtrag).

## Folgen

- **Positiv**: Kein Weg von `data-control` oder einem Runner zur Engine-API, solange der Starter hält. Seine Angriffsfläche ist ein kleiner, vollständig prüfbarer Parser.
- **Negativ**: Der Starter ist root-gleich. Ein Fehler in ihm wiegt schwer, deshalb gehört er in Penetrationstest und Fuzzing (M1).

## Bezüge

- MP-S11; SE-19, NF-01; Heft 11.3, 13.3.
