---
adr: 0003
title: Abhängigkeiten nach der Lizenzliste der Plattform, Sperre der Lizenzfallen
status: Proposed
date: 2026-11-17
deciders:
  - WilhelmSebastian
tags:
  - licensing
supersedes: null
superseded_by: null
---

# 0003. Abhängigkeiten nach der Lizenzliste der Plattform, Sperre der Lizenzfallen

## Kontext

Heft E15 und OS-03 bis OS-06 verlangen Abhängigkeiten nur nach der Lizenzliste von Flow. Heft 14.1 nennt Lizenzfallen, deren Paketmetadaten eine erlaubte Lizenz zeigen können, obwohl Gewichte oder neuere Fassungen nicht erlaubt sind.

## Entscheidung

- `license-allowlist.toml` übernimmt die erlaubten, bedingten und verbotenen SPDX-Mengen der Plattform unverändert; die verbotene Menge wird um FSL- und CC-BY-NC-Kennungen ergänzt (OS-05 nennt beide).
- Neu ist die Sektion `[denied_packages]`: Pakete, die unabhängig von ihren Metadaten abgewiesen werden (die drei Lizenzfallen aus Heft 14.1, die Python-Pakete sind). Die Namen stehen base64-kodiert, damit das Repository keine fremden Produkte nennt (OS-12).
- `certifi` (MPL-2.0, CA-Bündel als Daten, unverändert) ist wie in der Plattform als Ausnahme geführt.
- Geprüft werden die Werkzeugkette des Repositories und jedes Spike-Projekt (`spikes/*/uv.lock`) in `make check-licenses`; ab M4 jedes Paketset der Sandbox einschließlich transitiver Pakete.
- Die in Heft 14.1 Punkt 4 genannten Lücken (matplotlib, Pillow, die im Wheel von scikit-learn gebündelte GCC-Laufzeit) werden erst zugelassen, wenn sie im Paketset gebraucht werden, und dann mit eigenem ADR.

## Folgen

- **Positiv**: Eine Lizenzfalle scheitert, auch wenn ihre Metadaten erlaubt aussehen.
- **Negativ**: Neue Fallen müssen von Hand nachgetragen werden (OS-21: wöchentlicher Lauf ab dem ersten Release).

## Verworfene Alternativen

- **Eigene, weitere Liste** — würde von der Plattform abweichen, ohne dass das Heft es verlangt.

## Bezüge

- Heft 14.1; E15; OS-03 bis OS-06, OS-12, OS-21.
