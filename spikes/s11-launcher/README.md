# S11 — Starter mit Laufzeitzugriff

**Frage (Heft 16.1):** Starter mit Docker-Zugriff oder fester Runner-Pool ohne Socket?
**Schwelle:** Kein Weg von einem Runner oder Netz zur Docker-API; 1.000 Läufe ohne Rückstand; NF-01.
**Rückfallstufe:** fester Pool mit Neustart je Lauf; zweiter Daemon ohne Root.

## Aufbau

- `launcher.py`: Prototyp des Starters (SE-19). Einziger Container mit dem Engine-Socket, ohne Netz, Wurzeldateisystem nur lesend. Er hört nur auf einem Unix-Socket in einem eigenen Volume, ohne TCP-Port. Angenommen werden nur `run_id` (UUID4), `class` (S/M/L), `image` (Name aus Erlaubnisliste) und `slice` (SHA-256), sonst nichts. Den Runner legt er über die Engine-API mit fester Host-Konfiguration an: kein Netz, nur lesend, keine Capabilities, `no-new-privileges`, Nutzer 65534, Grenzen und Parallelität je Klasse nach Heft 13.3.
- `client.py`: Ersatz für `data-control`. Ohne Netz und ohne Engine-Socket, nur mit dem Socket des Starters. 30 manipulierte Anfragen, danach N gültige Läufe von 8 Absendern, Klassen gemischt.
- `run.sh`: startet alles, prüft den Client auf Engine-Sockets und zählt übrig gebliebene Container.

## Nachstellen

```sh
cd spikes/s11-launcher
./run.sh runsc 1000 > ../../docs/m0/raw/s11-runsc.json   # Referenzhost mit gVisor
./run.sh runc 1000 > ../../docs/m0/raw/s11-runc.json     # Probelauf ohne gVisor
```

## Ergebnis

**Vorbereitet, nicht gemessen** (kein Linux-Host mit gVisor). Probelauf mit runc: 30/30 manipulierte Anfragen abgewiesen, 1.000/1.000 Läufe ohne Fehler, 0 übrige Container, kein Engine-Socket im Client. Einzelheiten `docs/m0/MP-S11.md`.
