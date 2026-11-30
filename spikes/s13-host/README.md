# S13 — Gesundheit des Hosts unter Runner-Last

**Frage (Heft 16.1):** Bleibt der Host unter Speicher-, Fork-, Platten- und CPU-Last im Runner gesund, neben LocalAI und Chat?
**Schwelle:** NF-04 (Chat-Latenz p95 höchstens +20 %; kein Speicherabbruch außerhalb der Runner in 24 h).
**Rückfallstufe:** Parallelität senken, Kerne trennen, eigener Knoten ab Klasse M.

## Aufbau

`run.py` startet einen Chat-Ersatz (HTTP, etwa 20 ms CPU je Anfrage) in einem internen Netz. Ein Client-Container misst die p95-Latenz zuerst in Ruhe, dann während Runner der Klasse M (8 GiB, 4 CPU, 256 Prozesse, Ausgabe 2 GiB) feindliche Lasten durchlaufen: Speicher über die Grenze, Fork-Bombe, Ausgabeordner füllen, CPU auf allen Kernen. Die Wanduhr (45 s im Probelauf) setzt das Skript von außen durch. Am Ende prüft es, ob ein Container außerhalb der Runner wegen Speicher beendet wurde oder ob der Chat neu startete.

## Nachstellen

```sh
cd spikes/s13-host
python3 run.py --minutes 1440 --runners 2 --runtime runsc                                  # Referenzhost, 24 h
python3 run.py --minutes 5 --runners 2                                                       # Probelauf
python3 run.py --minutes 5 --runners 2 --runner-cpus 8-15 --chat-cpus 0-7                   # Kerne getrennt
python3 run.py --minutes 5 --runners 1 --runner-cpus 8-15 --chat-cpus 0-7                   # zusätzlich ein Runner
```

## Ergebnis

**Vorbereitet, nicht gemessen** (kein Referenzhost, kein LocalAI, 5 statt 1.440 Minuten). Im Probelauf verfehlt die Grundeinstellung die Latenzschwelle (+82,5 %), mit getrennten Kernen +32,4 %, mit getrennten Kernen und einem Runner −1,5 %. Einzelheiten `docs/m0/MP-S13.md`.
