# MP-S11 — Starter mit Laufzeitzugriff (Probelauf)

**Stand: vorbereitet, nicht gemessen.** Ohne Linux-Host mit gVisor zählt der Lauf nicht als bestanden; die Runner liefen mit runc auf Docker Desktop (macOS, arm64). **Gegen Nachbau geprüft, nicht am lebenden System.**

## Befehl und Rohdaten

`cd spikes/s11-launcher && ./run.sh runc 1000` → `docs/m0/raw/s11-runc.json`.

## Ergebnisse des Probelaufs

| Prüfung | Wert | Schwelle |
|---|---|---|
| Manipulierte Anfragen abgewiesen | 30/30 (Zusatzfelder wie `privileged`, `mounts`, `runtime`, `cmd`, `env`, `network`; fremde Images; falsche Klassen; Shell-Zeichen, Pfade, Großschreibung, Zeilenumbruch; kaputtes und übergroßes JSON; doppelte Lauf-ID) | alle |
| Gültige Läufe | 1.000/1.000 ohne Fehler, 679,8 s, 88 Läufe je Minute | ohne Rückstand |
| Wartezeit auf einen Platz, p95 | 9,99 s (Klasse S hat einen Platz, 8 Absender) | — |
| Anlegen bis Ende eines Kurzlaufs, p50 / p95 | 0,80 / 2,34 s | NF-01 ≤ 5 s (Vergleichswert, runc) |
| Engine-Socket im Client | keiner | kein Weg |
| Übrige Container nach dem Lauf | 0 | 0 |

## Befunde während des Baus

1. **Ein Zeilenumbruch am Ende des Ausschnitt-Hashs ging durch die Prüfung.** In Python passt `$` auch vor einem abschließenden `\n`. Gefunden durch den Fall `slice_newline`; behoben mit `fullmatch`. Regel für den Starter: Muster nur mit `fullmatch`.
2. **Ein nicht hashbarer Wert (`{"$ne": "S"}`) ließ den Handler abbrechen.** Die Anfrage blieb abgewiesen, aber ohne Grundcode. Behoben: zuerst den Typ prüfen, und jeder interne Fehler wird zu `rejected:internal`.

3. **Die Wanduhr je Klasse wurde nicht durchgesetzt.** Gefunden in S13: Ein Runner, dessen Python als PID 1 läuft, ignoriert Signale ohne eigenen Handler, und Kindprozesse erben keinen Alarm. Eine Fork-Bombe lief deshalb unbegrenzt weiter, eingedämmt auf 256 Prozesse und 4 CPUs. Behoben: Der Starter wartet höchstens die Wanduhr der Klasse und beendet den Runner dann von außen (Exit 137). Geprüft an einem hängenden Runner mit 3 s Wanduhr: beendet nach 3,3 s, 0 übrige Container. Der Lauf mit 1.000 Läufen oben lief vor dieser Änderung. Er berührt den Pfad nicht, weil kein Lauf die Wanduhr erreichte.

## Einordnung

- Der Starter läuft als root im Container, weil der Engine-Socket root gehört. Wer den Starter übernimmt, steuert die Engine. Seine Angriffsfläche ist deshalb auf das feste Anfrageformat beschränkt: keine Netzschnittstelle, kein Datenzugriff, kein Freitext.
- Ob ein Runner unter gVisor die Engine-API erreicht, prüfen die Angriffstests TS-02-05 (Socket) und TS-01 (Netz). Mit runc: kein Socket, kein Netz.
- Die Rückfallstufen (fester Pool, zweiter Daemon ohne root) sind nicht gebaut. Nötig werden sie nur, wenn der Starter am Referenzhost scheitert.

## Nachtrag 18.11.2026: Lauf mit gVisor im verschachtelten Daemon

**Gegen Nachbau geprüft, nicht am lebenden System.** Aufbau wie in MP-S1, Nachtrag „Vorlauf mit gVisor“. Befehl: `docker exec -w <repo> papaia-data-nested bash spikes/s11-launcher/run.sh runsc-hardened 1000` → `docs/m0/raw/s11-nested-runsc-hardened.json`.

| Prüfung | Wert |
|---|---|
| Manipulierte Anfragen abgewiesen | 30/30 |
| Gültige Läufe | 1.000/1.000 in 55,7 s (1.077 je Minute) |
| Wartezeit p95 | 0,63 s |
| Anlegen bis Ende eines Kurzlaufs, p50 / p95 | 0,084 / 0,108 s |
| Engine-Socket im Client | keiner |
| Übrige Container | 0 |

Der Starter funktioniert mit gVisor unverändert; die Laufzeit kommt nur über `LAUNCHER_RUNTIME`. Durchsatz und Zeiten sind etwa zwölfmal besser als im runc-Lauf auf Docker Desktop. Das liegt am inneren Daemon ohne Dateifreigabe und ohne die Engine-Schicht von Docker Desktop, nicht an gVisor. Absolute Werte gelten erst am Referenzhost.
