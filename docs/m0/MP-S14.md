# MP-S14 — SQL-Quellen über flow-egress

**Datum:** 18.11.2026 · **Rechner:** Entwicklungsrechner, Docker Desktop 29.2.1 (VM 16 CPU, 31 GiB, arm64) · Flow-Image `papaia-flow:dev` (Id in den Rohdaten), unverändert · PostgreSQL 18.3 · MS SQL Server 2022 RTM-CU28 (amd64, emuliert).

## Befehle und Rohdaten (in `spikes/s14-egress`)

| Quelle | Befehl | Rohdaten |
|---|---|---|
| PostgreSQL | `python3 run.py --rows 9000000 --reps 3` | `docs/m0/raw/s14-pg.json` |
| MS SQL | `python3 run.py --mssql --rows 9000000 --reps 3` | `docs/m0/raw/s14-mssql.json` |

## Ergebnisse

| Quelle | Bytes je Lesen | direkt MB/s (3 Läufe) | über flow-egress MB/s (3 Läufe) | Verhältnis der Mediane | TLS |
|---|---|---|---|---|---|
| PostgreSQL | 1.054.246.896 | 150,9 / 195,5 / 204,7 | 212,8 / 207,1 / 219,8 | **1,088** | TLSv1.3, `TLS_AES_256_GCM_SHA384`, alle Läufe |
| MS SQL (emuliert) | 990.895.896 | 60,9 / 61,2 / 59,7 | 58,9 / 59,5 / 67,0 | **0,977** | `encrypt_option = TRUE`, alle Läufe |

Schwelle ≥ 0,5 und TLS bis zur Quelle: **bestanden** für beide Quellen.

Weitere Beobachtungen:
- Klartext über die Weiterleitung wird von der Quelle abgewiesen (`pg_hba.conf rejects connection … no encryption`): Die Weiterleitung reicht TCP durch, TLS endet an der Quelle.
- Das Protokoll von `flow-egress` enthält je Verbindung Ziel, angeheftete Adresse und Byte-Zahlen, keine Inhalte.
- Ohne das Feld `connection` in einer Weiterleitung startet `flow-egress` ohne Meldung, bricht aber beim ersten Verbindungsaufbau mit `KeyError` ab. Vorschlag mit Patch: `docs/upstream/papaia-flow/0001-egress-forward-config-check.md`.

## Einordnung

- **Gegen Nachbau geprüft, nicht am lebenden System:** Quellen sind lokale Container in derselben VM, kein echtes Netz dazwischen. Der Engpass liegt bei beiden Quellen in Server und Client (Ausgabeformatierung), nicht in der Weiterleitung. Die Grenze von `flow-egress` selbst ist damit nicht gemessen, nur dass sie über diesen Werten liegt.
- MS SQL läuft emuliert (amd64 auf arm64); die absoluten Werte sind deshalb niedrig. Server und Client sind auf beiden Pfaden gleich emuliert, nur das Verhältnis zählt.
- Die erste Direktmessung bei PostgreSQL ist langsamer (Aufwärmen); der Median gleicht das aus.
- Statische Weiterleitungen genügen für den Spike. Für das Produkt braucht das Modul Weiterleitungen je freigegebener Verbindung, ohne Neustart (Bestandsaufnahme: TCP-Weiterleitungen nur statisch). Der Vorschlag an Flow folgt in M1.

## Entscheidung

ADR 0010 (Proposed).
