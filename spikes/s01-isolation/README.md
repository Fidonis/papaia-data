# S1 — Isolation mit gVisor auf den Referenz-Hosts

**Frage (Heft 16.1):** Trägt die Isolation mit gVisor auf den Referenz-Hosts (Bare Metal; Kunden-VM unter Proxmox, VMware und Hyper-V ohne verschachtelte Virtualisierung)?
**Schwelle:** TS-01 bis TS-03 ohne Erfolg; NF-01 und NF-02 gehalten; Testsuiten der Kernbibliotheken des Paketsets grün.
**Rückfallstufe:** Gast-VM, wo KVM vorhanden; sonst eigener Knoten für Runner; sonst kein freier Code in 1.0.

## Bausteine

| Datei | Zweck |
|---|---|
| `install-gvisor.sh` | Installation von `runsc` als Docker-Laufzeit: Download, SHA-512-Prüfung, `runsc install --platform=systrap`, Daemon neu laden. Führt der Betreiber mit root aus; das Modul nie. |
| `runner/Dockerfile`, `runner/requirements.lock` | Runner-Prototyp: festes Paketset aus Sperrdatei mit Hashes, nur Wheels, in der Endstufe kein `pip`, kein `ensurepip`, Build-Variablen der Basis geleert, Nutzer 65534. Ziel `selftest`: dasselbe plus pytest (`requirements-test.lock`), nur für die Bibliothekstests. |
| `../../tests/attack/probes.py`, `../../tests/attack/run_ts.py` | Proben TS-01 bis TS-03 (34 Fälle), zweimal in frischen Sandboxen. Netzproben nur gegen reservierte Dokumentationsadressen; kein Ziel außerhalb der Sandbox. |
| `nf01_start.py` | NF-01: 500 Starts, Zeit bis zur ersten Codezeile. |
| `nf02_overhead.py` | NF-02: Referenztraining in der Sandbox gegen einen gewöhnlichen Container, 10 Wiederholungen. |
| `libtests.sh` | Testsuiten von numpy, scipy (linalg, stats), pandas (frame, groupby), scikit-learn (linear_model, ensemble, preprocessing, model_selection) in der Sandbox. Ausgenommen sind Tests, die zur Laufzeit kompilieren (numpy f2py, mem_policy): Der Runner hat keinen Compiler. |

## Ablauf auf jedem Referenzhost (Betreiber)

```sh
sudo spikes/s01-isolation/install-gvisor.sh      # einmal je Host, root
spikes/run-reference.sh <host-tag>               # ohne root; S1, S11, S13 (24 h)
```

`run-reference.sh` schreibt einen Host-Steckbrief (`ref-host-<tag>.json`: Kernel, Virtualisierung, CPU, KVM, Docker- und runsc-Version) und alle Rohdaten als `docs/m0/raw/s01-*-<tag>.*`, `s11-<tag>.json`, `s13-<tag>.json`. Host-Kennungen: `baremetal`, `proxmox`, `vmware`, `hyperv`. Hosts jeweils **ohne** verschachtelte Virtualisierung (gVisor-Plattform systrap).

`install-gvisor.sh` installiert den fest eingetragenen Stand 20261102 und prüft das Archiv gegen die im Skript hinterlegte SHA-512 (aarch64, x86_64). Seit Herbst 2026 liefert gVisor ein Archiv `gvisor.tar.bz2` statt Einzeldateien; die erste Fassung des Skripts lud Einzeldateien unter `latest/` und wäre am Referenzhost mit HTTP 404 abgebrochen (festgestellt am 18.11.2026).

`nested/Dockerfile`: eigener Docker-Daemon mit runsc in einem privilegierten Container, für einen Vorlauf mit echtem gVisor auf dem Entwicklungsrechner, ohne die Host-Konfiguration zu ändern. Laufzeiten `runsc` und `runsc-hardened` (`--oci-seccomp`). Am 18.11.2026 mit Zustimmung der Produktverantwortung gelaufen, Ergebnisse in MP-S1.

## Ergebnis

**Nicht am Referenzhost gemessen.** Probelauf mit runc auf Docker Desktop und Vorlauf mit gVisor im verschachtelten Daemon (gegen Nachbau geprüft): `docs/m0/MP-S1.md`.
