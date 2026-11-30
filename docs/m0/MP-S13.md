# MP-S13 — Gesundheit des Hosts unter Runner-Last (Probelauf)

**Stand: vorbereitet, nicht gemessen.** Docker Desktop (VM mit 16 CPU, 31 GiB), runc statt gVisor, ohne LocalAI, 5 statt 1.440 Minuten. Der Chat ist ein Ersatz mit fester CPU-Last je Anfrage. **Gegen Nachbau geprüft, nicht am lebenden System.**

## Befehle und Rohdaten (in `spikes/s13-host`)

| Lauf | Befehl | Rohdaten |
|---|---|---|
| Grundeinstellung | `python3 run.py --minutes 5 --runners 2` | `docs/m0/raw/s13-dryrun.json` |
| Kerne getrennt | `python3 run.py --minutes 5 --runners 2 --runner-cpus 8-15 --chat-cpus 0-7` | `docs/m0/raw/s13-dryrun-cpuset.json` |
| Kerne getrennt, ein Runner | `python3 run.py --minutes 5 --runners 1 --runner-cpus 8-15 --chat-cpus 0-7` | `docs/m0/raw/s13-dryrun-cpuset-1runner.json` |

## Ergebnisse

| Einstellung | Chat p95 in Ruhe | Chat p95 unter Last | Anstieg | Schwelle +20 % | Speicherabbruch außerhalb der Runner |
|---|---|---|---|---|---|
| 2 Runner, alle Kerne | 17,5 ms | 31,9 ms | **+82,5 %** | verfehlt | keiner |
| 2 Runner, Kerne getrennt | 18,9 ms | 25,0 ms | **+32,4 %** | verfehlt | keiner |
| 1 Runner, Kerne getrennt | 22,4 ms | 22,1 ms | **−1,5 %** | bestanden | keiner |

Feindliche Lasten in allen drei Läufen (Exit-Code; „Wanduhr“ heißt von außen beendet):

| Last | Ausgang |
|---|---|
| Speicher über die Grenze | 137 durch die Speichergrenze, vor der Wanduhr |
| Fork-Bombe | bei 256 Prozessen gestoppt, durch die Wanduhr beendet |
| Ausgabeordner füllen | 1 (Platz voll bei 2 GiB) |
| CPU auf allen Kernen | auf 4 CPU begrenzt, durch die Wanduhr beendet |

Chat ohne Neustart, kein Container außerhalb der Runner wegen Speicher beendet, 0 übrige Container.

## Befunde

1. **Signale aus dem Runner beenden ihn nicht.** Im ersten Versuch blieb die Fork-Bombe über 20 Minuten stehen: Python als PID 1 ignoriert `SIGALRM` ohne Handler, und Kindprozesse erben keinen Alarm. Die Wanduhr muss von außen durchgesetzt werden. Das ist jetzt im Starter umgesetzt (MP-S11, Befund 3; ADR 0013).
2. **Grenzen je Runner allein schützen den Chat nicht.** Zwei Runner mit je 4 CPU belegen auf 16 Kernen rechnerisch nur die Hälfte. Trotzdem stieg die Latenz um 82 %. Getrennte Kerne helfen, reichen aber bei zwei Runnern nicht. Der Rest geht vermutlich über gemeinsame Speicherbandbreite, Caches und die VM; gemessen ist das nicht.
3. Die Ruhewerte schwanken zwischen den Läufen (17,5 bis 22,4 ms). Für fünf Minuten sind die Anstiege deshalb nur grob, auf ±5 Prozentpunkte. Gemessen wird NF-04 mit 24 h am Referenzhost neben LocalAI.

## Nachtrag 18.11.2026: Lauf mit gVisor im verschachtelten Daemon

**Gegen Nachbau geprüft, nicht am lebenden System.** Aufbau wie in MP-S1, Nachtrag „Vorlauf mit gVisor“. Runner mit `runsc-hardened`, sonst dieselben Befehle (`docker exec -w <repo> papaia-data-nested python3 spikes/s13-host/run.py --runtime runsc-hardened …`), 5 Minuten je Lauf. Das Statusfeld der Rohdaten nennt „Docker Desktop“, gemeint ist der innere Daemon in der Docker-Desktop-VM.

| Einstellung | Chat p95 in Ruhe | unter Last | Anstieg | Schwelle +20 % | Rohdaten |
|---|---|---|---|---|---|
| 2 Runner, alle Kerne | 19,1 ms | 61,7 ms | **+223,6 %** | verfehlt | `raw/s13-nested-all.json` |
| 2 Runner, Kerne getrennt | 40,1 ms | 40,7 ms | **+1,4 %** | bestanden | `raw/s13-nested-cpuset.json` |
| 1 Runner, Kerne getrennt | 34,3 ms | 40,4 ms | **+17,7 %** | knapp bestanden | `raw/s13-nested-cpuset-1runner.json` |

Feindliche Lasten:
- **Fork-Bombe:** endet unter gVisor nach 0,3 bis 2 s mit Exit-Code 2, ohne die Wanduhr. Unter runc lief sie bis zur Wanduhr. Ursache ist ein Absturz des Sentry von gVisor an der Prozessgrenze (MP-S1, Befund 4).
- **Speicher:** Exit-Code 137 durch die Grenze.
- **Ausgabeordner:** Exit-Code 1.
- **CPU:** durch die Wanduhr beendet.

Kein Container außerhalb der Runner wurde wegen Speicher beendet, der Chat lief ohne Neustart.

Befunde:

4. **Ohne Kerntrennung verschlechtert gVisor die Lage deutlich:** +224 % gegen +82,5 % unter runc. Der Sentry von gVisor und die Systrap-Behandlung kosten Rechenzeit, die die CPU-Grenze des Containers nach dieser Messung nicht vollständig erfasst. Die genaue Ursache ist nicht gemessen. Getrennte Kerne bringen den Anstieg unter die Schwelle.
5. Die Ruhewerte in den Läufen mit getrennten Kernen liegen doppelt so hoch wie ohne Trennung (34 bis 40 ms gegen 19 ms), weil der Chat dort auf 8 Kerne begrenzt ist und die Proben mitlaufen. Dass ein Runner einen höheren Anstieg zeigt als zwei, ist Rauschen. Der Unterschied liegt innerhalb der Schwankung von etwa ±15 Prozentpunkten bei 5 Minuten Laufzeit.

Folge für ADR 0017: Die Kerntrennung ist unter gVisor **Pflicht**, keine Rückfallstufe. Ob zwei Runner auf getrennten Kernen tragen, entscheidet der 24-Stunden-Lauf am Referenzhost.

## Entscheidung

ADR 0017.
