---
adr: 0026
title: Das Löschjournal bindet der Kern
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

# 0026. Das Löschjournal bindet der Kern

## Kontext

Jede Löschung im persönlichen Bereich schreibt vor ihrem Commit eine Zeile in das
Löschjournal `papaia-data.jsonl` am Sicherungsziel (BE-16); nach einer Wiederherstellung
wendet die Modulaktion `erasure-replay` die Zeilen erneut an. Bisher band die Compose-Datei
des Add-ons den ganzen Ordner `${PAPAIA_BACKUP_DIR}/erasure-journal` in `data` ein. Damit
konnte `data` auch die Journale anderer Module und `epoch` schreiben.

Der Kern ab 1.10.0 (Vertragsgeneration 14, CORE-062) lehnt ein Add-on, dessen
Compose-Datei `PAPAIA_BACKUP_DIR` oder etwas unter `erasure-journal` einbindet, in der
Verträglichkeitsprüfung ab, auch mit `--force`. Stattdessen legt der Kern mit dem Profil
`lifecycle` die Datei `<Modul>.jsonl` an (leer, Modus 0600, Eigentümer ist das Konto des
Konfigurationsordners) und bindet genau diese Datei in einen leeren Ordner der
Schreibdienste unter `/var/lib/papaia-backup/erasure-journal`. Schreibdienste sind die
Dienste der reservierten Aktionen `erasure-replay` und `person-erase` und der Dienst hinter
dem `exposes`-Eintrag der Art `me`. `<Modul>` ist der Name des Add-ons.

## Entscheidung

- Die Compose-Datei bindet nichts vom Sicherungsziel ein. `data` findet das Journal, wie
  bisher, unter `DATA_ERASURE_TARGET_DIR=/var/lib/papaia-backup/erasure-journal`.
- Das Journal heißt weiter `papaia-data.jsonl`: der Modulname der Zeilen ist der Name des
  Add-ons, `papaia-data`, also die Datei, die der Kern anlegt.
- Alle Zeilen schreibt `data`. `data` ist der Dienst von `erasure-replay` und des Eintrags
  `data.me`, also ein Schreibdienst; einen zweiten Schreiber gibt es nicht.
- `data` läuft als Konto des Konfigurationsordners (`${UID:-1000}:${GID:-1000}` aus der
  `.env` des Kerns), dem die Journaldatei gehört. Die Regel „numerischer Nutzer“ der
  Bildprüfung erlaubt das als eigene, begründete Abweichung `owner`
  (`deploy/images/images.toml`).
- Der Einmaldienst `data-erasure-key` übergibt außer der Kopie von `erasure-hmac` auch die
  Volumes `data-keys` und `papaia-erasure` an dieses Konto; das Image legt sie für uid
  10001 an, und eine Installation, die `data` noch als 10001 betrieb, läuft damit weiter.
- Ohne das Profil `lifecycle` gibt es am Ziel kein Journal: Löschungen gehen in die lokale
  Kopie mit vorläufiger Folgenummer, und die Gesundheit von `data` meldet das (Startprüfung
  des Kits).

## Folgen

- **Positiv**: Data erreicht am Sicherungsziel nur noch das eigene Journal; das Add-on
  besteht die Verträglichkeitsprüfung des Kerns 1.10.0, und `doctor erasure_journal`
  findet keinen fremden Schreibzugriff.
- **Negativ**: `data` läuft nicht mehr als feste uid 10001, sondern als Konto des
  Konfigurationsordners; bei einer Installation, die `papaia-ctl` als root betreibt, ist
  das root. Die Volumes wechseln beim ersten Start den Eigentümer.

## Verworfene Alternativen

- **Journal an `data` weiterreichen, `data` bleibt 10001** — die Datei gehört mit Modus
  0600 dem Konto des Konfigurationsordners; der Kern weist eine fremde oder für andere
  beschreibbare Datei zurück.
- **Eigener Schreibdienst neben `data`** — eine Löschung muss ihre Zeile vor dem eigenen
  Commit schreiben; ein zweiter Dienst brächte einen Aufruf mehr in jede Löschung und
  keinen Gewinn, solange `data` selbst Schreibdienst ist.

## Bezüge

- BE-16, RE-65; ADR 0023 (Lieferform).
- Kern: `tools/lib/erasure_journal.py`, README „Each module reaches its own journal
  alone“ unter `restore`.
