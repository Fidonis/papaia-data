# Glossar

Entwicklerdoku: Begriffe des Codes und der Spezifikation. Die Oberfläche nutzt diese Liste nicht; ihre Texte folgen allein dem Glossar des Plattform-Kits (`papaia_kit`, `make check-glossary`), die Hilfe unter `/help` zeigt dessen Begriffe.

Eigene Begriffe des Moduls (Heft 7, OS-11). Im Code englisch, in Oberflächen deutsch. Begriffe aus Flow (Ablauf, Freigabe, Anbieter, Lauf-Identität) und aus Studio (Datenklasse, Datensicht) gelten unverändert.

> **Offen:** Eine Sperrliste erkennbarer fremder Produktsprache liegt nicht vor. Die Liste unten ist deshalb **nicht** gegen eine solche Sperrliste geprüft (OS-11; `docs/spec/STATUS.md`, „Braucht die Produktverantwortung“). Ersatzbezeichner für den Fall eines Treffers stehen in der letzten Spalte.

| Begriff | Bezeichner | Bedeutung | Ersatz bei Treffer |
|---|---|---|---|
| Quelle | `source` | Herkunft von Daten: Datei, SQL, Datensicht, MCP-Werkzeug, Zufuhr | — |
| Verbindung | `connection` | Freigegebenes Objekt mit Zielhosts, Identitätsmodus und Geheimnisverweis | — |
| Datensatz | `dataset` | Registrierte Tabelle mit Eigner, Klasse, Zweck und Frist | — |
| Version | `dataset_version` | Unveränderlicher Stand eines Datensatzes, über seinen Hash adressiert | `dataset_state` |
| Ausschnitt | `extract` | Rechtegeprüfter, materialisierter Teil einer Version für genau einen Lauf | — |
| Etikett | `label` | Datenklasse und Leserklauseln eines Objekts | — |
| Merkmal | `feature` | Benannte, wiederverwendbare Ableitung aus Spalten | `derived_column` |
| Kennzahl | `measure` | Definierte Verdichtung mit erlaubten Dimensionen und k-Minimum | — |
| Auswertung | `analysis` | Kennzahlen, Dimensionen und Filter mit festem Ergebnisschema | — |
| Diagramm | `chart` | Auswertung mit gespeicherter Spezifikation | — |
| Dashboard | `dashboard` | Anordnung von Diagrammen mit Filtern, als freigegebene Version | `board` |
| Versuch | `experiment` | Aufgabenart, Ziel, Vorhersagezeitpunkt, Gütemaß, Aufteilung, Budget | `task` |
| Kandidat | `candidate` | Ein erzeugtes Skript mit Ergebnis innerhalb eines Versuchs | `attempt` |
| Vergleichslinie | `baseline` | Triviale Regel (Stufe 0) und klassische Suche mit fester Saat (Stufe 1) | — |
| Gerüst | `harness` | Deterministischer Teil, der teilt, ausführen lässt und bewertet | — |
| Testanteil | `holdout` | Gesperrter Teil der Daten, den nur `data-eval` liest | — |
| Modell, Modellversion | `model`, `model_version` | Registriertes Ergebnis mit Artefakt, Eingangsschema, Güte und Zustand | `model_package` |
| Modellkarte | `model_card` | Pflichtblatt je Modellversion: Zweck, Daten, Güte, Grenzen, Verfallsdatum | `model_sheet` |
| Bereitstellung | `deployment` | Freigegebene Modellversion im Betrieb, über einen Alias erreichbar | — |
| Paketset | `package_set` | Festgeschriebene Bibliotheken der Sandbox mit eigener Kennung | — |
| Planungsdienst | `data-planner` | Dienst, der als einziger ein Sprachmodell ruft; plant Auto ML, übersetzt Sprache in Auswertung und Diagramm (Heft 10.1, ADR 0002) | — |
| Planungsschleife | `planning loop` | Wiederholung aus Skript schreiben, in der Sandbox ausführen, verbuchen (Heft 10.2, Schritte 4 bis 6) | — |
| Starter | `data-launcher` | Einziger Dienst mit Zugriff auf die Container-Laufzeit | — |
| Runner | `data-runner` | Kurzlebige Sandbox je Schritt | — |
| Sammler | `collector` | Nimmt Ausgaben der Sandbox in fünf Arten an (Heft 11.3) | — |

## Dienste

`data-api`, `data-control`, `data-ingest`, `data-query`, `data-planner`, `data-launcher`, `data-runner`, `data-eval`, `data-serve`, `data-db` (Heft 10.1; `data-planner` nach ADR 0002).

## Rollen (Heft 8.2)

`data-viewer` Betrachter · `data-analyst` Analyst · `data-model-author` Modellautor · `data-owner` Dateneigner · `data-reviewer` Prüfer · `data-operator` Betreiber · `data-auditor` Revision.

## Datenklassen (Studio, geordnet)

`public` < `internal` < `partner_contact` < `personal` < `employee` < `confidential` < `special` < `professional_secret`. Eine unbekannte Klasse zählt als höchste.
