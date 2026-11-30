# S12 — Heiße Sicherung: Stillstand und Wiederherstellung

**Frage (Heft 16.1):** Wie lange steht das Modul bei der heißen Sicherung (100 GB unter Schreiblast), und ist die Wiederherstellung stimmig?
**Schwelle:** NF-05 (Stillstand je Sicherung höchstens 30 s); 20 Wiederherstellungen ohne unentdeckte Lücke.
**Rückfallstufe:** Label „append-only“ im Core; sonst Wartungsfenster.

## Aufbau

Wegwerf-Stack aus Docker-Objekten `papaia-data-s12-*` (internes Netz, drei Volumes):

- `writer.sh`: Schreiblast. Unveränderliche Dateien zu 4 MiB werden unter einem Zwischennamen geschrieben, umbenannt und erst danach im Katalog eingetragen (Datei vor Katalogzeile, OP-15). Wartet, solange der Katalog angehalten ist.
- `fill.sh`: füllt den Lake mit nicht komprimierbaren Dateien zu 256 MiB bis zur Zielgröße.
- `run.py`: baut den Sicherungsweg des Core nach (je Volume: einhängende Container anhalten, `tar czf` im Hilfscontainer, wieder starten) und vergleicht ihn mit dem vorgeschlagenen Label „append-only“ (Lake ohne Anhalten und ohne Kompression). Teil 1: kleiner Lake unter Dauerlast, 20 Sicherungen in der Reihenfolge Katalog vor Lake, jede in frische Volumes wiederhergestellt und geprüft, dazu 5 Kontrollen in umgekehrter Reihenfolge. Teil 2: Stillstand bei 10 und 100 GiB.
- `verify.sh`: Prüfung nach der Wiederherstellung. Die günstige Prüfung (Datei vorhanden, Größe stimmt) entspricht der von `data-control`. Gegen die Wahrheit wird jede katalogisierte Datei neu gehasht.

## Nachstellen

```sh
cd spikes/s12-backup
python3 run.py --sizes 10,100 --cycles 20 --control 5 > ../../docs/m0/raw/s12-run.json
```

Braucht etwa 330 GB freien Platz in der Docker-VM und gut eine Stunde.

## Ergebnis

Heutiger Weg: Stillstand des Lake 2.205 s bei 98,8 GiB, **NF-05 verfehlt**. Mit „append-only“: 0 s Lake, 3,8 s Katalog, **bestanden**. Wiederherstellung: 20/20 ohne unentdeckte Lücke. **Rückfallstufe gezogen** (ADR 0009). Einzelheiten `docs/m0/MP-S12.md`.
