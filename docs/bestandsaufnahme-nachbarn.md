# Bestandsaufnahme der Nachbarmodule

> **Abgelöst:** Diese Bestandsaufnahme begründete ADR 0004, die durch ADR 0022 abgelöst ist. Für das erste Release gelten der gemeinsame Integrationsvertrag (ADR 0020) und der Übergabevertrag an Studio (ADR 0022); die Lücken unten sind dafür gegenstandslos. Der Text bleibt als Stand vom 17.11.2026 erhalten.

Stand 17.11.2026, nur lesend erhoben. Grundlage: `papaia-flow` (HEAD `25ffcee`), `papaia-studio` (0.2.0), `papaia` (1.8.0, `ADDON_API` 5), `papaia-addons`, `papaia-knowledge-map`, `papaia-manager`, `papaia-assist`. Was fehlt, bekommt in papaia Data eine schmale Schnittstelle mit einem Nachbau (ADR 0004); im Anforderungsregister heißt alles, was nur dagegen geprüft ist, „gegen Nachbau geprüft“.

## Flow

| Fähigkeit | Was Flow heute liefert | Reife | Lücke für papaia Data |
|---|---|---|---|
| Geheimnisspeicher | `secret_store.py`: Geheimnisse hängen an einer Connection, nur schreibbar; Übergabe an Anbieter als Einmal-`secret_ref` (30 s, gebunden an Lauf, Schritt, Fence, Connection, Anbieter), Einlösung über `POST /provider/v1/secret-redemptions` mit mTLS und versiegelter Antwort; nur für Anbieter mit Vertrauensstufe `platform`/`operator` | implementiert, getestet | Keine Leseschnittstelle für Fremdmodule (gewollt). `data-ingest` muss als Flow-Anbieter auftreten und `secret_ref` einlösen |
| Ausgang `flow-egress` | HTTP CONNECT (Port 3128) je Anbieter-Netz, Ziele aus freigegebenen Connections dynamisch; TCP-Weiterleitungen je Ziel, aber **nur statisch** aus `egress.json`; Netze `internal` + `gateway_mode isolated`; `flow-doctor` prüft Isolation | CONNECT implementiert, TCP statisch | Dynamische, an eine Connection gebundene TCP-Weiterleitung für PostgreSQL und MS SQL (TDS); eigenes Anbieter-Netz für Data (Vorschlag `docs/upstream/papaia-flow/`) |
| Freigaben | Fest verdrahtete Arten: Release, Connection-Version, Anbieter-Registrierung; Schritt `approval@1` in Abläufen; Bindung an Digest, Funktionstrennung | implementiert, getestet | Keine eigene Freigabeart „Versuch“ oder „Modellversion“ für Fremdmodule. Übergang: Ablauf mit `approval@1`, gestartet über `POST /api/v1/runs` |
| Warteschlange | `flow-engine`: `SKIP LOCKED`, Lease 30 s, Fence aus Sequenz, Leadership-Epoche | implementiert, getestet | Auf Läufe von Flow zugeschnitten; dient als Muster, nicht als Bibliothek |
| Anbieter-Vertrag | `flow-contract` `v1alpha`: Manifest, CloudEvents-Hülle, OpenAPI beider Seiten, `Idempotency-Key`; Konformitätswerkzeug `flow-provider-test` (Stufen core, pull, async, back_channel, stream) | implementiert, getestet | Vertrag noch `v1alpha` (Risiko für AR-22) |
| Governance-Kette | `governance.append` über SQL-Funktion `flow_gov.append` mit eigenem Grant; Anker Ed25519; `verify` als Python-Funktion | implementiert, getestet | Kein Befehl und keine API `governance.verify`; Fremdmodule bräuchten eine DB-Rolle in der Flow-Datenbank oder eine API |
| Not-Aus | `flow_exec.kill_switches` mit Bereichen global, Ordner, Ablauf, Anbieter, Fähigkeit; `POST /api/v1/switches` | implementiert, getestet | Reichweite auf papaia Data (Fähigkeit Codeausführung) fehlt |
| Notzugriff | `emergency.py`, Rolle `flow-breakglass`, höchstens 4 h, zweite Person | implementiert, getestet | — |
| Rollen, Ordner | `flow-access`: Realm-Rollen × Ordnerrollen, Ordnertiefe ≤ 4, `matrix.decide` | implementiert, getestet | Rollen `data-*` sind eigene Realm-Rollen; Ordnerbindung nach demselben Muster |
| Lauf-Identitäten | Modi `service`, `caller`, `approver`, `owner`; Token-Tausch über Keycloak; Kontext-Assertion | implementiert, getestet | Dienst-Identität je Auftrag (AR-19) kommt aus Flow |
| Code-Schritt, Wissenslandkarte, Profil | ADR 0016, 0017, 0018 nur `Proposed`; kein Code | nur ADR | — |
| Fehlerkatalog | `catalogue/de.json`, `en.json` mit `text`, `cause`, `next`; Prüfer `check_error_catalogue.py` | implementiert | Muster wird mit Präfix `DATA-` übernommen |

Flow steht zwischen M2 (abgeschlossen) und M3 (Oberfläche). Entwicklungsstand: `postgres:18.3`, `keycloak:26.7.0`, Realm `flow-dev`.

## Studio

| Fähigkeit | Was Studio heute liefert | Lücke |
|---|---|---|
| Datenklassen | `papaia_studio_core.classes.DataClass`, geordnet: `public < internal < partner_contact < personal < employee < confidential < special < professional_secret`; `parse_data_class()` bildet Unbekanntes auf die höchste Klasse ab | Paket `papaia-studio-core` 0.2.0 (Apache-2.0) ist **nicht veröffentlicht**, nur als Workspace-Mitglied vorhanden; AN7 („gepinnte Bibliothek“) ist heute nur per Pfad oder Git-Verweis erfüllbar |
| k-Minimum | `presets.SPEC_K_MIN = 5`, nur erhöhbar; Sichten der Klasse `employee` müssen verdichten | — |
| Datensichten | `ViewConfig` im Gateway: benannte, parametrisierte, nur lesende Abfragen mit Eigner, Klasse, Zweck, k-Minimum, Identitätsmodus | Datensichten für eine Dienst-Identität von papaia Data mit Weitergabe der Klasse fehlen (Heft 13.7) |
| Statement-Wächter | `sql/guard.py` `check(text, dialect)` für PostgreSQL und MS SQL | Muster für AR-08; Code wird nicht kopiert (OS-22) |
| Identitätsmodi | `service` (gedeckelt), `user_context` (nur PostgreSQL, RLS), `user_token` | — |
| Label-Fluss | ADR 0020 (`Proposed`): Klasse + Leserklauseln, steigen nur | Gleiches Modell wird in papaia Data unabhängig umgesetzt (E5) |
| Konsole | React 19, Vite 8, TypeScript 6, eigene i18n, strenge CSP | Vorbild für `apps/console` |

## Core, Add-ons, Manager, Wissenslandkarte, Assist

- **Core** `papaia` 1.8.0: Profile über `profiles:` in eingebundenen Compose-Dateien, `ModuleSpec` in `tools/lib/modules.py`, Setup-Schalter, Labels `de.fidonis.module` steuern Status und Sicherung; Pins `keycloak:26.7.0`, `postgres:18.3`, `litellm:v1.108.3`. Ein Profil `data` existiert nicht (Vorschlag unter `docs/upstream/papaia/`).
- **Add-on-Vertrag** `ADDON_API` 5: vier Nähte (Netz, OIDC, LibreChat-MCP, Ingress); `networks.attach` für Core-Dienste fehlt (Heft 13.1).
- **Manager**: Kachel wird beim Rendern aus dem aktiven Profil berechnet (Muster RAG); Seite „Data“ nur als Vorschlag.
- **Wissenslandkarte**: Aufrufe immer mit der Identität der Person, nie mit einem Dienstkonto; widerspricht AN11 heute (Öffnung für Dienst-Identitäten fehlt).
- **Assist**: Eignungsprüfung mit Schwellen je Fähigkeit und „fehlender Lauf gilt als nicht bestanden“; Lesemodell ohne Werkzeuge, Antwort zählt nur bei Schemakonformität. Beides ist Muster für F-J5 und SE-12/SE-13.

## Befunde gegen Annahmen

- **AN7** (Datenklassen als gepinnte Bibliothek aus Studio): heute kein veröffentlichtes Paket. Bis zur Entscheidung führt papaia Data eine eigene, gleich geordnete Aufzählung hinter einer Schnittstelle mit Gleichheitstest gegen Studio (ADR 0004).
- **AN11** (Wissenslandkarte für Dienst-Identitäten): heute ausdrücklich nicht vorgesehen.
- **AN1** (Flow 1.0 vor papaia Data 1.0): Flow steht bei M3; Anbieter-Vertrag `v1alpha`.
