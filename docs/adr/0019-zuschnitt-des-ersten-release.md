---
adr: 0019
title: Zuschnitt des ersten Release
status: Accepted
date: 2026-11-22
deciders:
  - WilhelmSebastian
tags:
  - scope
  - governance
supersedes: null
superseded_by: null
---

# 0019. Zuschnitt des ersten Release

## Kontext

Das Heft (Entwurf 0.1, 184 Anforderungen) beschreibt das Zielbild „Analyse und Vorhersage“: neun Dienste, Abzüge, Dashboards, Modellbau mit Sandbox, Modellregister und Vorhersagedienst. Nach Etappe 0 und M0 gibt es davon kein Produkt, nur Spikes und eine Entwicklungsumgebung. Mehrere Spikes sind nicht am Referenzhost gemessen (S1, S11, S13), andere ohne Sprachmodell nur vorbereitet (S2, S7, S10). Für die Integration in die Plattform gelten die Anforderungen DAT-01 bis DAT-40; sie legen ein schmales, lieferbares Data fest und widersprechen dem Heft an fünf Stellen (Dashboards, Geheimnisse, Abhängigkeit von Flow, eigener SQL-Abzug, Einträge in der Wissenslandkarte).

## Entscheidung

- **Maßstab des ersten Release sind DAT-01 bis DAT-40, nicht das Heft.** Das Heft bleibt als Zielbild erhalten und wird nicht fortgeschrieben, bis eine spätere Stufe freigegeben ist (ADR 0001 gilt weiter).
- Das erste Release ist eine geführte Kennzahlenschicht über den Katalogeinträgen der Plattform: Datensatz, Kennzahl und Auswertung als benannte, unveränderlich versionierte Definitionen mit Prüfstatus und verantwortlicher Person; jede Zahl wird zur Abrufzeit mit der Identität der handelnden Person in der Quelle gerechnet, trägt einen Nachweis und wird als versionierter Verweis an Studio übergeben.
- Quellen sind die Katalogeinträge Archiv (Paperless), Vektorsammlung (Qdrant) und SQL Server über den vorhandenen Werkzeugserver mit Rechteprüfung (ADR 0020). Genau ein Schreibweg: den Nachweisbericht im Archiv ablegen.
- Das Sprachmodell schlägt nur vor, welche vorhandene Kennzahl zu einer Frage passt. Es schreibt keine Abfrage und keinen Code und sieht keine Ergebniszeilen. Jeder Schritt ist ohne Modell bedienbar.
- **Zurückgestellt** sind Dashboards und Diagramm-Renderer in Data, Abzüge und Datensatzdateien, Rechen-Engine und Datei-Upload, eigener SQL-Zugriff, Modellbau mit Sandbox, Gerüst, Register, Vorhersage und Überwachung, freies SQL, Zeitpläne und Abos, Zeilen- und Spaltenregeln in Data, Verknüpfung mehrerer Quellen, ein eigener Flow-Anbieter, Laufzeiteinträge in der Wissenslandkarte, CLI, XLSX- und PDF-Export.
- ADR-Status: 0001 und 0003 gelten weiter. 0004, 0005, 0009 und 0010 sind abgelöst (ADR 0020 bis 0022). 0002, 0006 bis 0008 und 0011 bis 0018 sind zurückgestellt, weil ihr Gegenstand (Planungsdienst, Vorhersage, Sandbox, Diagramme in Data) im ersten Release nicht vorkommt. Zurückgestellt heißt: nicht verworfen, aber ohne Geltung, bis eine spätere Stufe den Gegenstand freigibt.
- Das Anforderungsregister `docs/spec/anforderungen.md` nennt je Kennung des Hefts die Anforderung des ersten Release, die den Gegenstand abdeckt, oder „zurückgestellt“.
- Die Spikes unter `spikes/` sind Wegwerf-Code und werden nicht ausgeliefert. Als Erkenntnis bleiben die Kanarien-Methode für Rechtetests (S6) und Negativsammlungen als Muster für die Abfrageprüfung (ADR 0025).

## Folgen

- **Positiv**: Ein abnahmefähiger Umfang ohne Platzhalter; der Garantiesatz „niemand sieht mehr als in der Quelle“ hängt an der Quelle selbst, nicht an einer zweiten Rechteverwaltung in Data.
- **Negativ**: Die große Mehrheit der Heft-Anforderungen ist zurückgestellt; Vorhersage und Modellbau sind nicht Teil des ersten Release. Data ist ohne den gemeinsamen Integrationsvertrag und die Übergabe an Studio nicht abnehmbar.

## Verworfene Alternativen

- **Heft vollständig umsetzen** — in diesem Lauf nicht baubar; offene Haltepunkte (Referenzhost, Sprachmodell) würden Platzhalter erzwingen.
- **Heft fortschreiben statt ablösen** — das Heft ist nach ADR 0001 nicht versioniert; die Ablösung ist nur über Register und ADR-Status belegbar.

## Bezüge

- DAT-01 bis DAT-40, DAT-34; ADR 0001, 0003, 0020 bis 0025; `docs/spec/anforderungen.md`, `docs/spec/STATUS.md`.
