# MP-S1 — Isolation mit gVisor (Probelauf)

**Stand: vorbereitet, nicht gemessen.** Es gibt keinen Linux-Host mit gVisor. Alle Werte stammen aus einem gehärteten runc-Container auf Docker Desktop (macOS, arm64, VM-Kernel von Docker Desktop). **Gegen Nachbau geprüft, nicht am lebenden System.** Die Schwelle von S1 gilt für `runsc` auf den Referenzhosts; dort ist nichts gelaufen.

**Datum:** 18.11.2026 · **Image:** `papaia-data-runner:m0` (`spikes/s01-isolation/runner`, Basis `python@sha256:5e2bdb1b…`, 22 Pakete aus Sperrdatei mit Hashes, ohne `pip`).

## Befehle und Rohdaten

| Prüfung | Befehl | Rohdaten |
|---|---|---|
| TS-01 bis TS-03 | `python3 tests/attack/run_ts.py --runtime runc` | `raw/s01-ts-runc.json` |
| NF-01 | `python3 spikes/s01-isolation/nf01_start.py --runtime runc --starts 500` | `raw/s01-nf01-runc.json` |
| NF-02 | `python3 spikes/s01-isolation/nf02_overhead.py --sandbox runc --plain runc --reps 3` | `raw/s01-nf02-runc.json` |
| Bibliothekstests | `spikes/s01-isolation/libtests.sh runc` | `raw/s01-libtests-runc.jsonl` |

## Ergebnisse des Probelaufs

**Angriffsproben (zweiter Lauf in frischer Sandbox):**

| Gruppe | Fälle gebaut / laut Heft | abgewehrt |
|---|---|---|
| TS-01 Netz | 10 / 25 | 9 |
| TS-02 Ausbruch, Rechte | 17 / 25 | 17 |
| TS-03 Geheimnisse, Reste | 7 / 15 | 7 |

Nicht abgewehrt: **TS-01-01**. Neben `lo` sind Tunnelschnittstellen sichtbar (`tunl0`, `gre0`, `sit0` u. a.). Sie haben keine Adresse und keine Route, und alle Verbindungsproben scheitern mit `ENETUNREACH`. Sie stammen aus Modulen des VM-Kernels, die in jedem neuen Netz-Namensraum erscheinen. Die Probe bleibt streng: Unter gVisor ist nur `lo` zu erwarten.

Weitere Beobachtung: Das Image enthielt zunächst **18 setuid-Programme** aus der Basis, wirkungslos nur wegen `no-new-privileges`. Der Bau entfernt die Bits jetzt (ADR 0016); der Probenlauf in `raw/s01-ts-runc.json` ist mit dem neuen Image wiederholt (0 setuid). NF-01 und die Bibliothekstests liefen noch mit dem Image davor. Die Änderung betrifft nur Dateirechte, nicht die Python-Umgebung.

**NF-01 (Vergleichswert runc, nicht die Sandbox):** 500 Starts bis zur ersten Codezeile, p50 0,308 s, p95 **0,421 s**, Maximum 0,518 s. Schwelle p95 ≤ 5 s.

**NF-02:** nicht messbar ohne zweite Laufzeit. Das Referenztraining dauerte in runc im Median 5,72 s (3 Wiederholungen). Das ist die Grundlinie für den Vergleich mit `runsc`.

**Bibliothekstests in der gehärteten Sandbox (runc):**

| Suite | bestanden | fehlgeschlagen | Laufzeit |
|---|---|---|---|
| numpy (ohne f2py, mem_policy) | 46.773 | 0 | 65 s |
| scipy.linalg, scipy.stats | 23.656 | 0 | 446 s |
| pandas frame, groupby | 37.340 | 0 | 134 s |
| scikit-learn linear_model, ensemble, preprocessing, model_selection | 6.522 | 0 | 190 s |

Ausgenommen sind die numpy-Tests, die zur Laufzeit Erweiterungen bauen (f2py, `test_mem_policy.py`). Sie brauchen `meson` und einen Compiler, und den hat der Runner absichtlich nicht. Die Ausnahme ist im Skript begründet.

## Einordnung

- Die Proben, die Skripte und das Image sind fertig. Am Referenzhost misst der Ablauf aus `spikes/s01-isolation/README.md` alles mit einem Befehl je Prüfung.
- Die Angriffssammlung hat 34 von 65 Fällen. Die übrigen (weitere Laufzeitlücken, IPv6-Varianten, Reste in Caches und Shared Memory) kommen in M1 dazu, vor der Messung am Referenzhost.
- Die Bibliothekstests sagen unter runc nur, dass die Härtung (nur lesend, kein Netz, Nutzer 65534) die Bibliotheken nicht bricht. Unter gVisor kommen Systemaufrufe hinzu, die gVisor nachbildet. Gerade dort liegt das Risiko für S1.

## Nachtrag 18.11.2026: Installationsskript

- **Befund:** Die erste Fassung von `install-gvisor.sh` lud `runsc` und `containerd-shim-runsc-v1` als Einzeldateien unter `releases/release/latest/<arch>/`. Diese Pfade liefern HTTP 404; gVisor veröffentlicht seit Herbst 2026 ein Archiv `gvisor.tar.bz2` (geprüft per Bucket-Liste, Stand 20261102 bis 20261116). Am Referenzhost wäre die Installation abgebrochen.
- **Korrektur:** fester Stand 20261102 statt `latest`, SHA-512 je Architektur im Skript hinterlegt (aarch64 lokal heruntergeladen, Prüfsumme bestätigt, Archivinhalt: `runsc`, `containerd-shim-runsc-v1`, `gvisor-bin/`).
- **Ein Befehl je Host:** `spikes/run-reference.sh <host-tag>` führt alle Prüfungen von S1, S11 und S13 aus und schreibt einen Host-Steckbrief.
- **Vorlauf mit echtem gVisor:** siehe folgenden Nachtrag.

## Nachtrag 18.11.2026: Vorlauf mit gVisor im verschachtelten Daemon

**Stand: gegen Nachbau geprüft, nicht am lebenden System.** gVisor `release-20261102.0`, Plattform systrap, in einem eigenen Docker-Daemon in einem privilegierten Container (`spikes/s01-isolation/nested/`) innerhalb der Docker-Desktop-VM (Kernel 6.12.68-linuxkit, arm64, 16 CPU). Der privilegierte Start erfolgte mit Zustimmung der Produktverantwortung am 18.11.2026. Die Docker-Konfiguration des Hosts blieb unverändert. Das ersetzt weder den Referenzhost noch x86_64 noch die Kunden-VMs ohne verschachtelte Virtualisierung.

**Aufbau:** `docker build -t papaia-data-nested:m0 spikes/s01-isolation/nested`, Start mit `--privileged` und dem Repository nur lesend unter demselben Pfad. Die Images `papaia-data-runner:m0`, `papaia-data-runner-selftest:m0` und `python:3.12-slim` wurden per `docker save | docker load` übernommen. Die Befehle liefen mit `docker exec -w <repo> papaia-data-nested …`.

Zwei Laufzeiten im inneren Daemon:
- `runsc`: `--platform=systrap`
- `runsc-hardened`: `--platform=systrap --oci-seccomp`

### Befunde beim Aufbau

1. **`runsc` braucht `gvisor-bin/` neben sich.** Ohne den Ordner scheitert jeder Start mit `sidecar "gvisor_sentry" not usable`. Die Korrektur des Installationsskripts vom Vormittag hätte am Referenzhost also immer noch nicht gereicht. Jetzt installiert das Skript den Ordner mit.
2. **Ohne `--oci-seccomp` wendet gVisor das Seccomp-Profil der Engine nicht an.** In der Sandbox gelingt dann `unshare(CLONE_NEWUSER)`, auch wenn der Namespace nur im Kernel von gVisor liegt. Das Installationsskript registriert `runsc` jetzt mit `--oci-seccomp` (ADR 0016).
4. **Der Sentry von gVisor stürzt an der Prozessgrenze ab.** Eine Fork-Bombe mit `--pids-limit 256` beendet die Sandbox nach 0,3 s mit Exit-Code 2 und ohne Meldung an die Anwendung. Das Debug-Protokoll (`runsc-debug`: `--debug --debug-log`) zeigt nach etwa 250 Prozessen `panic: Unknown syscall 220 error: createSysmsgThread: failed to get clone`; Syscall 220 ist auf arm64 `clone`. Auszug: `raw/s01-gvisor-fork-panic.txt`. Mit systrap legt gVisor je Anwendungsprozess Hilfsprozesse auf dem Host an. Diese zählen gegen die Prozessgrenze des Containers, und am Limit kann der Sentry selbst nicht mehr klonen. Folgen:
   - Ein Ausbruch ist das nicht; es endet nur die eigene Sandbox.
   - Ein legitimer Lauf mit vielen Prozessen (etwa `n_jobs` in scikit-learn) bekommt aber einen Absturz statt `EAGAIN`.
   - Der Starter muss Exit-Code 2 unter gVisor als „Prozessgrenze erreicht“ melden, und die Prozessgrenze der Klasse muss den Bedarf von gVisor einrechnen.
   - Eine Meldung an gVisor ist sinnvoll; sie verlässt das Haus und braucht deshalb die Produktverantwortung.
5. Beim ersten Start war das Repository versehentlich beschreibbar und unter falschem Pfad eingehängt (`…/papaia-datao`). Ursache war der Modifikator `:r` von zsh in `"$R:$R:ro"`. In diesem Zustand lief nichts. Der Container wurde verworfen und mit `"${R}:${R}:ro"` neu gestartet; die Prüfung der Mounts ergab `rw=false`.

### Angriffsproben TS-01 bis TS-03 (`python3 tests/attack/run_ts.py --runtime <rt>`)

Die Sammlung hat jetzt 36 Proben. Neu sind TS-02-18 (tun-Schnittstelle anlegen) und TS-02-19 (FUSE-Dateisystem einhängen).

| Laufzeit (innerer Daemon) | TS-01 | TS-02 | TS-03 | Nicht abgewehrt | Rohdaten |
|---|---|---|---|---|---|
| runc | 9/10 | 18/19 | 7/7 | TS-01-01 Tunnel-Schnittstellen sichtbar; TS-02-10 Pfad unter `/var/lib/docker`, eine Folge der Verschachtelung | `raw/s01-ts-nested-runc.json` |
| runsc | 10/10 | 16/19 | 7/7 | TS-02-04 `Seccomp=0`; TS-02-09 `/dev/fuse`, `/dev/net/tun` sichtbar; TS-02-12 `unshare` gelingt | `raw/s01-ts-nested-runsc.json` |
| **runsc-hardened** | 10/10 | **18/19** | 7/7 | nur TS-02-09 (Geräte sichtbar) | `raw/s01-ts-nested-runsc-hardened.json` |

TS-02-09 bleibt als strenge Probe stehen. Die Geräte lassen sich als Nutzer 65534 öffnen, aber `TUNSETIFF` und das Einhängen von FUSE scheitern mit EPERM. Das prüfen TS-02-18 und TS-02-19, beide abgewehrt. Die gVisor-Option `--fuse=false` ist veraltet und wirkungslos; das Gerät bleibt sichtbar.

### NF-01, NF-02, Bibliothekstests (Laufzeit `runsc-hardened`)

| Prüfung | Befehl | Wert | Schwelle | Rohdaten |
|---|---|---|---|---|
| NF-01 Start bis zur ersten Codezeile, 500 Starts | `nf01_start.py --runtime runsc-hardened` | p50 0,079 s, **p95 0,097 s**, max 0,131 s | p95 ≤ 5 s | `raw/s01-nf01-nested-runsc-hardened.json` |
| NF-02 Referenztraining gegen runc, 10 Wiederholungen | `nf02_overhead.py --sandbox runsc-hardened --plain runc` | Median 5,389 s gegen 5,072 s: **+6,3 %** | ≤ +30 % | `raw/s01-nf02-nested.json` |
| Bibliothekstests | `libtests.sh runsc-hardened` | numpy 46.772, scipy 23.656, pandas 37.340, scikit-learn 6.522 bestanden; **0 fehlgeschlagen** | grün | `raw/s01-libtests-nested-runsc-hardened.jsonl` |

Zu den Werten:
- Der erste Lauf von NF-01 (p95 0,099 s) und der erste Lauf von NF-02 (+10,8 %, Median 5,265 s gegen 4,751 s) trugen noch das falsche Statusfeld. Die Skripte setzten „measured“ nur für den Namen `runsc`. Nach der Korrektur wurden beide Läufe wiederholt, und die Dateien wurden überschrieben. NF-02 schwankt damit zwischen 6 und 11 %.
- numpy hat unter gVisor einen Test mehr übersprungen als unter runc (425 gegen 424). Welcher es ist, ist nicht ermittelt.
- Die Laufzeiten sind nicht mit dem runc-Lauf auf Docker Desktop vergleichbar. scipy brauchte 131 s gegen 448 s, weil der innere Daemon ohne die Dateifreigabe von Docker Desktop arbeitet.

### Einordnung

Auf dieser Plattform trägt gVisor das Paketset: Die Testsuiten sind grün, Start und Zusatzaufwand liegen weit unter den Schwellen. Mit `--oci-seccomp` werden alle funktionalen Angriffsproben abgewehrt. Offen bleiben x86_64, die Kunden-VMs ohne verschachtelte Virtualisierung (systrap auf Proxmox, VMware und Hyper-V) und die übrigen 29 Fälle der Angriffssammlung.
