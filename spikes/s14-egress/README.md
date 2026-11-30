# S14 — SQL-Quellen über flow-egress

**Frage (Heft 16.1):** Trägt `flow-egress` SQL-Quellen (PostgreSQL, MS SQL) bei 1 GB Lesen?
**Schwelle:** mindestens 50 % des Durchsatzes der Direktverbindung; TLS bis zur Quelle.
**Rückfallstufe:** Import in Scheiben außerhalb der Arbeitszeit; mit Studio über dessen Gateway.

## Aufbau

- Unverändertes Image von Flow (`papaia-flow:dev`, Einstieg `flow-egress`), eigene Konfiguration `egress.json`: eine zielgebundene TCP-Weiterleitung je Quelle.
- Zwei interne Netze: Quellnetz (nur Datenbank) und Anbieternetz `10.231.141.0/24`, dessen einziger Weg hinaus `flow-egress` ist.
- PostgreSQL 18.3 mit TLS (`pg-tls.sh`: Zertifikat entsteht im Container beim Start; `pg_hba` weist Klartext ab). 9 Mio. Zeilen, 1,05 GB als `COPY … TO STDOUT`.
- MS SQL Server 2022 (Image nur für amd64, läuft hier emuliert), Verschlüsselung erzwungen (`sqlcmd -N`, `bcp -Ym`). 9 Mio. Zeilen, 0,99 GB per `bcp queryout`. Administratorkennwort je Lauf zufällig erzeugt, nirgends gespeichert.
- Je Pfad drei Wiederholungen; Ergebnis ist das Verhältnis der Mediane.

## Nachstellen

```sh
cd spikes/s14-egress
python3 run.py > ../../docs/m0/raw/s14-pg.json
python3 run.py --mssql > ../../docs/m0/raw/s14-mssql.json
```

## Ergebnis

PostgreSQL 1,09, MS SQL 0,98 des Direktdurchsatzes, TLS in allen Läufen — **bestanden**, Rückfallstufe nicht gezogen. Einzelheiten `docs/m0/MP-S14.md`, ADR 0010.
