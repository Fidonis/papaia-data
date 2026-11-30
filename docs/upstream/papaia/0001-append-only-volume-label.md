# Vorschlag an den Core: Volume-Label „append-only“ und Haken je Modul

> **Nicht weiter verfolgt:** Der Vorschlag gehört zu ADR 0009, die durch ADR 0021 abgelöst ist. Das erste Release hält keinen Lake; gesichert wird nur die Datenbank über den Sicherungsweg der Plattform.

**Betrifft:** Sicherung über `papaia-ctl backup` (`tools/lib/backup.py`, Weg über `tar czf` in einem Hilfscontainer).
**Gefunden in:** Spike S12 des Moduls Analyse und Vorhersage (MP-S12, ADR 0009).

## Befund

Heute hält die Sicherung je Volume alle einhängenden Container an und archiviert mit gzip. Im Nachbau stand das Modul bei 98,8 GiB unveränderlicher Parquet-Dateien 36,7 Minuten (gzip einkernig, etwa 45 MiB/s). Der Zielwert von Flow und des Moduls ist 30 Sekunden.

## Vorschlag

1. **Label `de.fidonis.backup=append-only`** an einem Volume: Die Sicherung hält keine Container an und archiviert ohne Kompression (`tar cf`). Nach `tar` sind Rückgabewert 1 und „file changed as we read it“ zulässig, weil nur Zwischendateien sich ändern. Solche Volumes kommen nach allen anderen Volumes desselben Moduls an die Reihe.
2. **Label `de.fidonis.backup=skip`** für Volumes ohne Sicherung (im Modul `data-uploads`, `data-runs`; Heft 13.4).
3. **Haken je Modul** vor und nach der Sicherung (Befehl im Dienst-Container, Zeitgrenze). Das Modul nutzt sie, um Löschläufe zu sperren.
4. **Stillstand je Volume** im Sicherungsprotokoll und auf der Sicherungsseite des Managers.

## Messung, auf die sich der Vorschlag stützt

| 98,8 GiB | Stillstand |
|---|---|
| heute (anhalten, gzip) | 2.204,7 s |
| append-only | 0 s (Archivzeit 113,5 s) |

20 Wiederherstellungen in der Reihenfolge „angehaltene Volumes vor append-only“ ohne Lücke; Rohdaten im Modul-Repo unter `docs/m0/raw/s12-run.json`.

## Patch

Folgt in M1 zusammen mit dem Vorschlag für das Core-Profil `data`, nach Abstimmung der Label-Namen. Bis dahin arbeitet das Modul mit Wartungsfenster (ADR 0009).
