---
adr: 0024
title: Audit ohne Flow
status: Accepted
date: 2026-11-22
deciders:
  - WilhelmSebastian
tags:
  - security
  - governance
supersedes: null
superseded_by: null
---

# 0024. Audit ohne Flow

## Kontext

Das Heft legte Freigaben, Verbindungen, Rollen und Not-Aus in die Governance-Kette von Flow (SE-33) und das Zugriffsprotokoll in Flow-nahe Strukturen (SE-34). Im ersten Release ist Flow keine Voraussetzung (ADR 0023); trotzdem muss jede Abfrage an eine Quelle und jedes Schreiben nachvollziehbar sein (DAT-25).

## Entscheidung

- Data schreibt ein eigenes Audit in seine Datenbank: einen Eintrag je Abfrage an eine Quelle, je Schreiben, je Statuswechsel, je Definitionsänderung, je Übergabe und je Verwaltungsaktion, auch bei Ablehnung.
- Felder: Zeit, Person, Herkunft (Oberfläche, Studio, Chat), Aktion, Objekt mit Version, Quelle und Fähigkeit, Ergebnis mit Fehlercode, Zeilenzahl, Dauer, Korrelationskennung. Ergebniszeilen, Zellinhalte, Prompts und Token-Werte stehen nie im Audit.
- Das Ereignisformat ist das gemeinsame Audit-Format der Plattform; Data reicht die Einträge zusätzlich an die Audit-Sammelstelle des Kerns weiter, wenn sie vorhanden ist. Fehlt sie, bleibt das Audit in Data vollständig.
- Lesen darf das Audit nur die Verwalterrolle; Personen sehen im persönlichen Bereich eine Zusammenfassung ihrer eigenen Einträge (DAT-37).

Nachtrag 02.12.2026 (Data #5): Die Sammelstelle des Kerns, `papaia-audit`, nimmt nur Mandantenzertifikate ihrer eigenen Ingest-CA an, keines der Plattform-PKI, und speichert eine Zeile nur, wenn ihr `writer` mit der Quelle des Zertifikats beginnt. Data liefert deshalb mit dem Audit-Zertifikat, das der Kern für die Quelle `papaia-data` nach `infra/audit/clients/papaia-data` ausstellt (`client.crt`, `client.key`, `ca.crt`); jede Zeile nennt den Schreiber `papaia-data`. Der Einmaldienst `data-audit-init` kopiert die drei Dateien vor jedem Start für das Konto von `data` (alle oder keine, keine Verknüpfung, als Ganzes umbenannt; root mit `CHOWN` und `DAC_OVERRIDE`, ohne Netz). `data` liest sie aus `DATA_AUDIT_CLIENT_DIR` bei jeder Zustellung und erneut, sobald sich eine ändert, und prüft den Server gegen `ca.crt` des Ordners. Fehlen die Dateien oder taugen sie nicht, startet Data trotzdem und die Zeilen warten vollständig in der Outbox; nur eine Adresse ohne https verhindert den Start. Die drei Dateivariablen `DATA_AUDIT_CERT_FILE`, `DATA_AUDIT_KEY_FILE` und `DATA_AUDIT_CA_FILE` entfallen.

## Folgen

- **Positiv**: Nachvollziehbarkeit ohne Laufzeitabhängigkeit; Freigaben ersetzt der Prüfstatus mit Vier-Augen-Prinzip in Data.
- **Negativ**: Keine kryptografische Kette wie in Flow; die Unveränderlichkeit stützt sich auf Datenbankrechte und die Sammelstelle des Kerns.

## Verworfene Alternativen

- **Governance-Kette von Flow (SE-33)** — macht Flow zur Voraussetzung.

## Bezüge

- DAT-03, DAT-25, DAT-37; ADR 0023.
