---
adr: 0027
title: Modellschlüssel als Datei aus dem Einmaldienst
status: Accepted
date: 2026-11-30
deciders:
  - marko-boehm
tags:
  - security
  - operations
supersedes: null
superseded_by: null
---

# 0027. Modellschlüssel als Datei aus dem Einmaldienst

## Kontext

Der Kern stellt Data einen eigenen Schlüssel für das Modell-Gateway aus und schreibt ihn
als `PAPAIA_MODEL_KEY` in die `.env` des Add-ons (`$PAPAIA_CONFIG_DIR/addons/papaia-data/.env`,
Modus 0600); eine Schlüsseldatei schreibt der Kern 1.10.0 nicht. `data` liest den
Schlüssel aus einer Datei (`DATA_MODEL_KEY_FILE`, Vorgabe `/run/secrets/data-model.key`),
nie aus seiner Umgebung. Bisher reichte die Compose-Datei ihn als Compose-Secret aus
der Umgebungsvariable weiter (`secrets: data-model-key: environment: PAPAIA_MODEL_KEY`).

Compose legt ein solches Secret beim Start als Datei in das Dateisystem des Containers.
Docker Compose 5.6.0 und 5.7.1 lehnen das für einen Dienst mit `read_only: true` ab
(„cannot create secret … in read-only service data: `file` is the sole supported
option“); `data` startet dann nicht. Ein Secret der Art `file` bräuchte eine Datei auf
dem Host, die es nicht gibt.

## Entscheidung

- Die Compose-Datei hat kein Secret mehr. Der Einmaldienst `data-erasure-key`, der schon
  die Kopie von `erasure-hmac` schreibt, liest die `.env` des Add-ons schreibgeschützt
  (Bind mit `create_host_path: false`) und schreibt den Wert von `PAPAIA_MODEL_KEY` mit
  Modus 0400 für das Konto des Konfigurationsordners in das neue Volume
  `data-model-key`; eine vorbereitete Kopie ersetzt eine frühere durch Umbenennen.
- Er liest die Datei wie der Kern (`parse_env_file`): die letzte Zeile der Variablen,
  Leerraum und ein Paar Anführungszeichen um den Wert entfernt. Fehlt der Schlüssel, ist
  die Kopie leer; `data` meldet das im Protokoll und schaltet Vorschläge ab, alles andere
  läuft weiter (PLT-41-A6).
- `data` bindet `data-model-key` schreibgeschützt unter `/run/secrets` ein. Pfad,
  Variable und Image bleiben unverändert, `data` bleibt `read_only: true`, und der
  Schlüssel steht in keiner Umgebung eines Containers.
- Der Einmaldienst behält seine Rechte (root, `CHOWN`, `DAC_READ_SEARCH`, kein Netz,
  schreibgeschützt); `DAC_READ_SEARCH` deckt das Lesen der `.env` ab. Das Volume wird nie
  gesichert: der Kern stellt den Schlüssel neu aus.

## Folgen

- **Positiv**: Data startet unter Compose 5.6 und 5.7 mit schreibgeschütztem `data`; der
  Schlüssel bleibt eine Datei, die nur das Konto von `data` lesen kann.
- **Negativ**: Der Einmaldienst sieht die ganze `.env` des Add-ons (Datenbankpasswörter
  eingeschlossen), wenn auch ohne Netz und nur für einen festen Befehl. Wie bisher liest
  `data` den Schlüssel beim Start: ein neuer Schlüssel steht nach dem nächsten Lauf des
  Einmaldienstes (jedes `up`) in der Datei und wirkt mit dem nächsten Start von `data`.

## Verworfene Alternativen

- **`read_only: false` für `data`** — gibt die Härtung des Dienstes für eine Datei auf.
- **Schlüssel als Umgebungsvariable des Einmaldienstes** — kleiner, legt den Schlüssel
  aber dauerhaft in die Konfiguration des beendeten Containers (`docker inspect`).
- **Secret der Art `file`** — braucht eine Schlüsseldatei auf dem Host, die der Kern
  1.10.0 nicht schreibt; eine Datei, die der Einmaldienst erst schreibt, gibt es beim
  Anlegen von `data` noch nicht.

## Bezüge

- PLT-41-A6; ADR 0023 (Lieferform), ADR 0026 (Einmaldienst `data-erasure-key`).
- Kern: `docs/model-gateway.md` (Ablage des Modulschlüssels), `tools/lib/model_gateway.py`,
  `tools/lib/sh/lifecycle.sh` (`_model_keys_sync`).
