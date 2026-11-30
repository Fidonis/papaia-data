# Entscheidungen

Entscheidungen des Moduls (Rangfolge aus Heft 7, im Zweifel die engere Lesart). Jede steht als ADR unter `docs/adr/`. Mit dem Zuschnitt des ersten Release (ADR 0019, D25) gelten D7 bis D24 nur noch, soweit ihr ADR unten nicht als abgelöst oder zurückgestellt geführt ist.

| Nr. | ADR | Entscheidung | Verworfene Alternative | Grund |
|---|---|---|---|---|
| D1 | 0001 | Lastenheft und Rollenpapiere liegen nicht im Repository | Versionierung | Interne Einschätzungen sind nach einer Veröffentlichung nicht zurückzunehmen (Accepted) |
| D2 | 0002 | Planungsdienst heißt `data-planner` statt des Heft-Bezeichners | Heft-Bezeichner | Bezeichner nach der Aufgabe; Garantiesatz unberührt |
| D3 | 0003 | Lizenzliste der Plattform, zusätzlich Sperre der Lizenzfallen nach Paketname | nur SPDX-Prüfung | Metadaten einer Falle können erlaubt aussehen (OS-05) |
| D4 | 0004 | Schmale Schnittstellen zu Flow und Studio mit Nachbau | eigene Logik oder kopierter Code | E2, OS-22; Flow-Lücken laut Bestandsaufnahme |
| D5 | — | Zuordnung der Anforderungen zu M1 bis M6 (`anforderungen.md`): Teile des Garantiesatzes in den ersten Meilenstein, in dem ihr Gegenstand entsteht | Zuordnung nur nach Themen aus Heft 16.2 | Garantiesatz in jeder Etappe vollständig |
| D6 | — | Commit-Adresse `@fidonis.de` wie in den Schwestermodulen (Rechte-Register) | private Adresse aus der globalen Git-Einstellung | OS-02, Rechte-Register erlaubt nur `fidonis.de` |
| D7 | 0005 | Dashboards lesen vorverdichtete Tabellen (S3) | Abfragen auf den Rohdaten | S3 Teil A verfehlt (p95 3,32 s), Rückfallstufe 0,16 s |
| D8 | 0006 | Zweitformat und Stapelvorhersage für nicht überführbare Pipelines (S4) | nur ONNX | S4 19/22 = 86,4 % gegen 90 % |
| D9 | 0007 | Geschlossene Diagramm-Teilmenge, Prüfung auf dem Server, Rendern mit Interpreter (S5) | Prüfung im Browser | Schemaprüfung im Browser bricht ohne `unsafe-eval` |
| D10 | 0008 | Leckprüfungen des Gerüsts, Gruppenaufteilung, Mindestgröße des Holdouts, Prüfung 2b gegen F3 (S9, S2) | nur Sprung über Stufe 1 | F3 sonst unerkannt, sobald Stufe 1 dieselben Spalten sieht |
| D11 | 0009 | Lake als „append-only“ sichern, bis dahin Wartungsfenster (S12) | heutiger Weg mit Anhalten und gzip | 2.205 s Stillstand bei 98,8 GiB gegen 30 s |
| D12 | 0010 | SQL-Quellen über zielgebundene Weiterleitungen von `flow-egress` (S14) | eigener Ausgang des Moduls | Durchsatz 0,98 bis 1,09 der Direktverbindung |
| D13 | 0011 | Sammler mit fünf Arten; Diagramme aus Läufen nur aus Serveraggregaten (S6) | Diagramme aus Kandidatenausgaben | k-Regel hing an selbst gemeldetem `n` |
| D14 | 0012 | Rückschlusstest als Bedingung jeder Herabstufung (S8) | Herabstufung nach Modellart | `rf_d12` verfehlt die Schwelle auch bei 100k |
| D15 | 0013 | Starter als einziger Halter des Laufzeit-Sockets, festes Anfrageformat, Wanduhr von außen (S11) | fester Pool | Probelauf 30/30 abgewiesen; Pool bleibt Rückfallstufe |
| D16 | 0014 | Namen gelten als Daten; Aliasstufe vorbereitet (S7) | Namen im Auftragsteil | normalisierte Namen tragen lesbare Anweisungen |
| D17 | 0015 | Ampel und Vergleichssatz am selben Arbeitspunkt; fachliche Regel als Vergleich (S10) | Ampel nach PR-AUC | Widerspruch zwischen Ampel und Satz |
| D18 | 0016 | Runner-Image ohne Installer und setuid; Freigabe freien Codes erst nach Messung am Referenzhost (S1) | Freigabe nach Probelauf mit runc | gVisor nicht geprüft |
| D19 | — | Ausnahme `hypothesis` (MPL-2.0) nur im Selbsttest-Image (ADR 0016) | pandas-Tests weglassen | Schwelle S1 verlangt Testsuiten der Kernbibliotheken |
| D20 | 0017 | Runner auf eigenen Kernen; höchstens ein Runner bis zur Messung am Referenzhost (S13) | Parallelität nach Heft 13.3 | Probelauf: +82 % bzw. +32 % Chat-Latenz bei zwei Runnern |
| D21 | 0018 | Vergleichslinie zuerst; freier Modellcode erst nach Messung der Referenzmodelle; Stufe 1 sieht dieselben Spalten (S2) | Modellcode als Kern des Ablaufs | S2 nicht gemessen; F3 entging einer schwächer ausgestatteten Stufe 1 |
| D22 | — | Vorlauf mit gVisor in einem privilegierten Container mit eigenem Daemon (S1, S11, S13), mit Zustimmung der Produktverantwortung am 18.11.2026 | Warten auf den Referenzhost | Host-Konfiguration bleibt unberührt; Installationsskript und Paketset früh geprüft |
| D23 | 0016 | gVisor fest auf Stand 20261102 mit SHA-512, registriert mit `--oci-seccomp` | `latest`, Standardoptionen | `latest` ändert sich ungeprüft; ohne `--oci-seccomp` gelingen TS-02-04 und TS-02-12 |
| D24 | 0017 | Kerntrennung unter gVisor Pflicht | als Rückfallstufe | Vorlauf: +224 % Chat-Latenz ohne Trennung |
| D25 | 0019 | Maßstab des ersten Release sind DAT-01 bis DAT-40; das Heft bleibt Zielbild. ADR 0004, 0005, 0009, 0010 abgelöst durch 0020 bis 0022; 0002, 0006 bis 0008, 0011 bis 0018 zurückgestellt | Heft vollständig umsetzen oder fortschreiben | Heft in diesem Lauf nicht baubar; Ablösung nur über Register und ADR-Status belegbar (ADR 0001) |
| D26 | 0020 | Quellen nur als Katalogeinträge über den gemeinsamen Integrationsvertrag mit der Identität der Person; kein Treiber, kein Geheimnis in Data | SQL über Weiterleitungen von `flow-egress` (ADR 0010) | zweiter Weg neben dem Werkzeugserver, Geheimnis in Flow |
| D27 | 0021 | Keine Ablage von Ergebnissen; gesichert wird nur die Datenbank | vorverdichtete Tabellen, Lake (ADR 0005, 0009) | Ergebnisablage über Personen hinweg |
| D28 | 0022 | Versioniertes Übergabeobjekt ohne Daten an Studio; Studio fragt mit der Identität der betrachtenden Person | Schnittstellen mit Nachbau (ADR 0004) | Dashboards baut Studio; Flow ist keine Voraussetzung |
| D29 | 0023 | Zwei Container: Dienst und Datenbank | Core-Profil mit neun Diensten | Gegenstände der weiteren Dienste zurückgestellt |
| D30 | 0024 | Eigenes Audit in Data, Weitergabe an die Sammelstelle des Kerns | Governance-Kette von Flow | Flow ist keine Voraussetzung |
| D31 | 0025 | Abfragen nur aus Definitionen, Übersetzer und davon getrennter Wächter, danach die Quelle | Abfragen aus Sprache | Modellausgabe ist nicht vertrauenswürdig |

## Stand der ADRs

Stand 22.11.2026 (ADR 0019). `Superseded` heißt abgelöst, `Deferred` zurückgestellt: ohne Geltung, bis eine spätere Stufe den Gegenstand freigibt.

| ADR | Titel | Status | Geltung |
|---|---|---|---|
| 0001 | [Arbeitsspezifikation außerhalb der Versionierung](../adr/0001-arbeitsspezifikation-ausserhalb-der-versionierung.md) | Accepted | gilt |
| 0002 | [Bezeichner des Planungsdienstes und herstellerneutrale Sprache](../adr/0002-bezeichner-des-planungsdienstes.md) | Deferred | zurückgestellt durch 0019 |
| 0003 | [Abhängigkeiten nach der Lizenzliste der Plattform, Sperre der Lizenzfallen](../adr/0003-abhaengigkeiten-lizenzliste.md) | Proposed | gilt |
| 0004 | [Schmale Schnittstellen zu Flow und Studio mit Nachbau](../adr/0004-schmale-schnittstellen-zu-flow-und-studio.md) | Superseded | abgelöst durch [0022](../adr/0022-uebergabevertrag-an-studio.md) |
| 0005 | [Dashboards lesen vorverdichtete Tabellen](../adr/0005-dashboards-auf-vorverdichteten-tabellen.md) | Superseded | abgelöst durch [0021](../adr/0021-keine-ablage-von-ergebnissen.md) |
| 0006 | [Zweitformat und Stapelvorhersage für nicht überführbare Pipelines](../adr/0006-zweitformat-und-stapelvorhersage.md) | Deferred | zurückgestellt durch 0019 |
| 0007 | [Geschlossene Diagramm-Teilmenge, Prüfung auf dem Server, Rendern mit Interpreter](../adr/0007-diagramm-teilmenge-und-interpreter.md) | Deferred | zurückgestellt durch 0019 |
| 0008 | [Leckprüfungen des Gerüsts, Gruppenaufteilung und Mindestgröße des Holdouts](../adr/0008-leckpruefungen-des-geruests.md) | Deferred | zurückgestellt durch 0019 |
| 0009 | [Sicherung des Lake als „append-only“, bis dahin Wartungsfenster](../adr/0009-sicherung-append-only-und-wartungsfenster.md) | Superseded | abgelöst durch [0021](../adr/0021-keine-ablage-von-ergebnissen.md) |
| 0010 | [SQL-Quellen über zielgebundene Weiterleitungen von flow-egress](../adr/0010-sql-quellen-ueber-flow-egress.md) | Superseded | abgelöst durch [0020](../adr/0020-quellen-nur-ueber-den-integrationsvertrag.md) |
| 0011 | [Sammler mit fünf Arten; Diagramme aus Läufen nur aus Serveraggregaten](../adr/0011-sammler-und-diagramme-aus-serveraggregaten.md) | Deferred | zurückgestellt durch 0019 |
| 0012 | [Rückschlusstest mit drei Angriffen als Bedingung jeder Herabstufung](../adr/0012-rueckschlusstest-vor-herabstufung.md) | Deferred | zurückgestellt durch 0019 |
| 0013 | [Starter als einziger Halter des Laufzeit-Sockets, festes Anfrageformat](../adr/0013-starter-mit-festem-anfrageformat.md) | Deferred | zurückgestellt durch 0019 |
| 0014 | [Namen gelten als Daten; Aliasstufe als vorbereitete Rückfallstufe](../adr/0014-namen-als-daten-und-aliasstufe.md) | Deferred | zurückgestellt durch 0019 |
| 0015 | [Ampel und Vergleichssatz am selben Arbeitspunkt; fachliche Regel als Vergleich](../adr/0015-urteil-am-arbeitspunkt.md) | Deferred | zurückgestellt durch 0019 |
| 0016 | [Runner-Image ohne Installer und setuid; Isolation erst nach Messung am Referenzhost](../adr/0016-runner-image-und-angriffsproben.md) | Deferred | zurückgestellt durch 0019 |
| 0017 | [Runner auf eigenen Kernen, Parallelität vorsichtig, Wanduhr von außen](../adr/0017-runner-kerne-getrennt.md) | Deferred | zurückgestellt durch 0019 |
| 0018 | [Vergleichslinie zuerst; freier Modellcode erst nach Messung der Referenzmodelle](../adr/0018-vergleichslinie-zuerst-bis-modellmessung.md) | Deferred | zurückgestellt durch 0019 |
| 0019 | [Zuschnitt des ersten Release](../adr/0019-zuschnitt-des-ersten-release.md) | Accepted | gilt |
| 0020 | [Quellen nur über den gemeinsamen Integrationsvertrag](../adr/0020-quellen-nur-ueber-den-integrationsvertrag.md) | Accepted | gilt |
| 0021 | [Keine Ablage von Ergebnissen](../adr/0021-keine-ablage-von-ergebnissen.md) | Accepted | gilt |
| 0022 | [Übergabevertrag an Studio](../adr/0022-uebergabevertrag-an-studio.md) | Accepted | gilt |
| 0023 | [Lieferform: ein Dienst und eine Datenbank](../adr/0023-lieferform-ein-dienst-und-eine-datenbank.md) | Accepted | gilt |
| 0024 | [Audit ohne Flow](../adr/0024-audit-ohne-flow.md) | Accepted | gilt |
| 0025 | [Abfragen aus Definitionen, zweifach geprüft](../adr/0025-abfragen-aus-definitionen-zweifach-geprueft.md) | Accepted | gilt |
| 0026 | [Das Löschjournal bindet der Kern](../adr/0026-loeschjournal-bindet-der-kern.md) | Accepted | gilt |
| 0027 | [Modellschlüssel als Datei aus dem Einmaldienst](../adr/0027-modellschluessel-als-datei-aus-dem-einmaldienst.md) | Accepted | gilt |
