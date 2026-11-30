---
adr: 0016
title: Runner-Image ohne Installer und setuid; Isolation erst nach Messung am Referenzhost
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - sandbox
  - security
  - spike
supersedes: null
superseded_by: null
---

# 0016. Runner-Image ohne Installer und setuid; Isolation erst nach Messung am Referenzhost

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Ohne Ausführung erzeugten Codes gibt es kein Runner-Image. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

S1 ist nicht am Referenzhost gemessen (MP-S1). Mit einem gehärteten runc-Container wurden 33 von 34 Proben abgewehrt. Die Bibliothekstests liefen grün, und der Start dauert p95 0,42 s.

Nachtrag 18.11.2026: Ein Vorlauf mit echtem gVisor in einem verschachtelten Daemon auf dem Entwicklungsrechner ist gegen Nachbau geprüft:
- Mit `--oci-seccomp` wurden 35 von 36 Proben abgewehrt.
- NF-01 p95 0,097 s, NF-02 +6 bis +11 %.
- Bibliothekstests 114.290 bestanden, 0 fehlgeschlagen.

## Entscheidung

- **Runner-Image:** zweistufiger Bau aus fester Basis (Digest). Pakete kommen nur aus der Sperrdatei mit Hashes und nur als Wheels. In der Endstufe gibt es kein `pip`, kein `ensurepip` und keine Build-Variablen der Basis. Neu: Die setuid- und setgid-Bits werden im Bau entfernt. Pytest steckt nur im getrennten Ziel `selftest`. Dort liegt auch `hypothesis` (MPL-2.0, bedingt zulässig), das die pandas-Testsuite importiert. Es bleibt unverändert, wird nur vom Paketmanager installiert und nie ausgeliefert. Die Ausnahme steht in `license-allowlist.toml`.
- **Härtung je Lauf:** kein Netz, nur lesend, `tmpfs` mit `noexec`, keine Capabilities, `no-new-privileges`, Nutzer 65534, Grenzen der Klasse, Wanduhr von außen (ADR 0013).
- **Angriffssammlung** unter `tests/attack/`: Sie läuft nur in der eigenen Sandbox, Netzziele sind nur Dokumentationsadressen. In M1 wird sie auf die 65 Fälle des Hefts ergänzt.
- **Gebündelte native Bibliotheken:** Die Wheels von numpy und scipy bringen eigene Bibliotheken mit: OpenBLAS, LAPACK, die GCC-Laufzeit (GPL-3.0 mit GCC-Ausnahme) und bei scipy `libquadmath` (LGPL-2.1-or-later, laut Liste bedingt zulässig). Alle liegen unverändert als dynamisch geladene Bibliotheken vor. `check_licenses.py` sieht nur Paket-Metadaten; in M1 liest es zusätzlich die `LICENSE.txt` der Wheels. Bevor das Runner-Image ausgeliefert wird, braucht `libquadmath` einen Eintrag unter `[exceptions]` mit dieser ADR.
- **Konfiguration von gVisor:** fester Stand (zuerst 20261102) mit hinterlegter SHA-512, installiert samt `gvisor-bin/`. Registriert wird mit `--platform=systrap --oci-seccomp`: Das Seccomp-Profil der Engine gilt so als zweite Schicht auch in der Sandbox. Im Vorlauf schloss das die Proben TS-02-04 und TS-02-12 (MP-S1, Nachtrag „Vorlauf mit gVisor“).
- **Prozessgrenze unter gVisor:** Die Hilfsprozesse von systrap zählen gegen `--pids-limit`. Am Limit stürzt der Sentry ab, die Sandbox endet mit Exit-Code 2. Die Prozessgrenze je Klasse wird deshalb am Referenzhost mit Last aus `n_jobs` neu bemessen. Der Starter des Produkts meldet Exit-Code 2 unter gVisor als „Prozessgrenze erreicht“ (ADR 0013; entschieden, nicht gebaut).
- **Isolation:** Die Freigabe von freiem Code setzt die Messung am Referenzhost mit `runsc` voraus (Bare Metal sowie VMs unter Proxmox, VMware und Hyper-V). Scheitert sie, gelten die Rückfallstufen aus Heft 16.1 in dieser Reihenfolge.

## Folgen

- **Positiv**: Der Ablauf am Referenzhost ist ein Befehl je Prüfung. Das Image lässt sich nachbauen und prüfen.
- **Negativ**: Bis zur Messung ist offen, ob gVisor auf x86_64 und auf den Kunden-VMs ohne verschachtelte Virtualisierung trägt. Gemessen ist nur arm64, verschachtelt in einer VM.

## Bezüge

- MP-S1; TS-01 bis TS-03, NF-01, NF-02; Heft 11.3, 13.3, 16.1; ADR 0013.
