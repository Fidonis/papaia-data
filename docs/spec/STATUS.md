# STATUS

**Stand (22.11.2026):** erstes Release (0.1.0) im Bau, Zuschnitt nach ADR 0019. Maßstab sind die Anforderungen DAT-01 bis DAT-40; das Lastenheft bleibt Zielbild und wird nicht fortgeschrieben. Ausgeliefert ist noch nichts.
**Gegenstand des ersten Release:** eine geführte Kennzahlenschicht über den Katalogeinträgen der Plattform: Datensatz, Kennzahl und Auswertung als versionierte Definitionen mit Prüfstatus, Rechnung zur Abrufzeit mit der Identität der Person in der Quelle, Nachweis an jeder Zahl, Übergabe an Studio als versionierter Verweis ohne Daten. Zwei Container (Dienst und Datenbank), lauffähig ohne Flow und ohne Studio (ADR 0020 bis ADR 0025).
**Die Spikes unter `spikes/` sind nicht ausgeliefert:** Sie sind Wegwerf-Code aus M0 und kein Teil eines Release; ihre Messberichte unter `docs/m0/` bleiben als Begründung der zurückgestellten ADRs erhalten.

## Zurückgestellt

Nicht Teil des ersten Release (ADR 0019): Dashboards und Diagramm-Renderer in Data, Abzüge, Lake und Rechen-Engine, Datei-Upload, eigener SQL-Zugriff, Modellbau mit Sandbox, Gerüst, Modellregister, Vorhersage und Überwachung, freies SQL, Zeitpläne und Abos, Zeilen- und Spaltenregeln in Data, Verknüpfung mehrerer Quellen, eigener Flow-Anbieter. Das Register `docs/spec/anforderungen.md` nennt je Kennung des Hefts „Erstes Release: DAT-nn“ oder „zurückgestellt“.

## ADRs

0001 und 0003 gelten. 0019 bis 0025 legen das erste Release fest. 0004, 0005, 0009 und 0010 sind abgelöst, 0002, 0006 bis 0008 und 0011 bis 0018 zurückgestellt. Übersicht: `docs/spec/ENTSCHEIDUNGEN.md`, Abschnitt „Stand der ADRs“.

## Repository

- Pipeline, Lizenzprüfung und Repo-Regeln: `make ci` (DAT-31, DAT-34); kein Remote (DAT-34).
- Prüfung der Dokumentverweise: `make check-doc-links`, Teil von `make lint`.
- Entwicklungsumgebung `deploy/compose/dev/` (eigener Realm `data-dev`): Entwicklerwerkzeug, nicht Teil der Auslieferung (ADR 0023).

## Vorgeschichte M0 (nicht ausgeliefert)

Etappe 0 abgeschlossen am 17.11.2026 (`berichte/E0.md`), M0 (Spikes) am 18.11.2026 (`berichte/M0.md`). Gemessen: S3, S4, S5 (Rendern), S6, S8, S9, S12, S14. Nicht am Referenzhost gemessen: S1, S11, S13. Vorbereitet, nicht gemessen: S2, S7, S10. Die Empfehlungen der Spikes betreffen das Zielbild; ihre ADRs sind abgelöst oder zurückgestellt.

| Spike | Ergebnis (Kurzform) | ADR | Stand des ADR |
|---|---|---|---|
| S1 | nicht am Referenzhost gemessen; Vorlauf gVisor 35/36 Proben abgewehrt | 0016 | zurückgestellt |
| S2 | vorbereitet, nicht gemessen | 0018 | zurückgestellt |
| S3 | Teil A verfehlt (p95 3,32 s gegen 3 s), Rückfallstufe besteht | 0005 | abgelöst durch 0021 |
| S4 | verfehlt (19/22 = 86,4 % gegen 90 %) | 0006 | zurückgestellt |
| S5 | Rendern ohne `unsafe-eval` 9/9, Negativsammlung 64/64 | 0007 | zurückgestellt |
| S6 | 1.000 Läufe, 0 Kanarien außerhalb des Etiketts | 0011 | zurückgestellt; Kanarien-Methode bleibt Erkenntnis |
| S7 | vorbereitet, nicht gemessen | 0014 | zurückgestellt; Grundsatz in 0025 |
| S8 | Laufzeit bestanden, `rf_d12` verfehlt | 0012 | zurückgestellt |
| S9 | F1 bis F5 bestanden, F3 nur mit Prüfung 2b | 0008 | zurückgestellt |
| S10 | vorbereitet | 0015 | zurückgestellt |
| S11 | nicht am Referenzhost gemessen; Vorlauf 30/30 abgewiesen | 0013 | zurückgestellt |
| S12 | Konsistenz bestanden, NF-05 verfehlt | 0009 | abgelöst durch 0021 |
| S13 | nicht am Referenzhost gemessen; Kerntrennung nötig | 0017 | zurückgestellt |
| S14 | PostgreSQL 1,09, MS SQL 0,98 gegen Direktverbindung | 0010 | abgelöst durch 0020 |

Die Vorschläge unter `docs/upstream/` (Label „append-only“ für den Core, Prüfung der Egress-Konfiguration in Flow) gehören zu abgelösten ADRs und werden für das erste Release nicht verfolgt.

## Braucht die Produktverantwortung

1. **Kopfvermerk im lokalen Lastenheft:** `docs/spec/lastenheft.md` ist nach ADR 0001 nicht versioniert und erhält den Vermerk „abgelöst durch die Anforderungen DAT-01 bis DAT-40“ in der lokalen Arbeitskopie; im Verlauf belegt ist die Ablösung nur über Register und ADR-Status.
2. **Remote des Repositories** (DAT-31, DAT-34): bis dahin läuft die Pipeline lokal.
3. Für eine spätere Stufe mit Vorhersage bleiben offen: Linux-Referenzhost mit Sandbox-Laufzeit (S1, S11, S13), Zugang zu Referenzmodellen (S2, S5, S7), Testpersonen (S10), Lizenz der nativen Bibliotheken im Runner-Image (ADR 0016), Meldung an gVisor (MP-S1, Befund 4, vorbereitet, nicht gesendet).
4. **Sperrliste fremder Produktsprache** für die Prüfung von `docs/glossary.md` (OS-11).
5. Penetrationstest, Piloten, rechtliche Prüfung (Name, Marke, Zweckbestimmung, CRA-Rolle).
