# Data betreiben: Installation, Upgrade, Sicherung, Wiederherstellung

Betriebshinweise für Betreiber der Plattform. Die Einzelheiten der Installation
stehen in [deploy/papaia-addon/README.md](../deploy/papaia-addon/README.md).

## Installation

Data wird als Add-on des Kerns installiert (`papaia-ctl addon install
papaia-data`). Voraussetzungen aus dem Kern:

- das Sicherungsziel (`PAPAIA_BACKUP_DIR`, `papaia-ctl backup target init`) mit
  dem Ordner `erasure-journal/`,
- der Installationsschlüssel `erasure-hmac` unter
  `$PAPAIA_CONFIG_DIR/security/` (Profil `lifecycle` des Kerns).

Ohne den Schlüssel startet Data nicht; Compose legt ihn bewusst nicht an. Das
Sicherungsziel bindet Data nicht selbst ein (ADR 0026): Mit dem Profil
`lifecycle` legt der Kern `erasure-journal/papaia-data.jsonl` an und bindet
genau diese Datei in `data` ein, das dafür als Konto des
Konfigurationsordners läuft. Fehlt das Journal am Ziel, schreibt Data
Löschungen in die lokale Kopie mit vorläufiger Folgenummer, und die
Gesundheit meldet das Ziel als nicht erreichbar.

## Upgrade

Ein neues Image bringt die Datenbank `data-db` beim Start auf seinen Stand,
bevor es Anfragen annimmt: alle fehlenden Migrationen in einer Transaktion,
gegen Doppelstart gesperrt. Ein zweiter Start ändert nichts. Schlägt eine
Migration fehl, startet Data nicht, das Protokoll nennt die Migration, und
die Datenbank bleibt im Zustand vor der Migration. Zurück geht es nur über
einen Wiederherstellungspunkt von vor dem Upgrade (`papaia-ctl rollback -y`).

Data deaktivieren und wieder aktivieren (`addon stop`/`addon start`, oder
`addon uninstall` ohne `--clean-up` und erneut `addon install`) erhält alle
Definitionen, Versionen, Prüfstatus und Audit-Einträge.

## Sicherung

`papaia-ctl backup` sichert die Volumes `data-db` (Definitionen, Versionen,
Prüfstatus, Verwendungen, Vorhaben, Audit-Ausgang) und `data-keys` (private
Schlüssel der beiden Clients von Data). Nie gesichert werden `papaia-erasure`
(lokale Kopie des Löschjournals), `data-erasure-key` (Kopie des
Installationsschlüssels) und `data-model-key` (Kopie des Modellschlüssels, den
der Kern neu ausstellt). Data speichert keine Ergebniszeilen einer Quelle;
keine Sicherung enthält deshalb eine.

## Löschjournal

Löscht eine Person in „Mein Bereich“ ihre Vorhaben, schreibt Data vorher je
Vorhaben eine Zeile nach
`<Sicherungsziel>/erasure-journal/papaia-data.jsonl` (lokale Kopie im Volume
`papaia-erasure`). Die Zeile nennt nur Kennung (`project:<id>`), Art, Zeit,
Grund und den HMAC der Person, nie eine Frage oder einen Titel. Kann die Zeile
nicht geschrieben werden, wird nichts gelöscht. Die Datenbank merkt sich die
zuletzt angewandte Zeile.

## Wiederherstellung

- `papaia-ctl restore` und `papaia-ctl rollback` spielen `data-db` zurück und
  führen vor dem Start von Data die Modulaktion `erasure-replay` aus. Sie
  löscht jedes Vorhaben erneut, das das Journal nach der zuletzt angewandten
  Zeile nennt. Scheitert sie (Sicherungsziel nicht erreichbar, Journal
  beschädigt oder lückenhaft), bleibt Data aus; der Kern wiederholt sie beim
  nächsten Start.
- Ohne Journal am Sicherungsziel (Profil `lifecycle` aus, die Voreinstellung des
  Kerns) wendet die Aktion die lokale Kopie im Volume `papaia-erasure` an. Der
  Kern warnt, wenn die Kopie vor dem zurückgespielten Stand endet oder fehlt;
  dann sind die Löschungen seit dem Sicherungsstand von Hand zu wiederholen.
  `restore --restart-clean` und `rollback` löschen das Volume, die Kopie fehlt
  danach.
- Wurde ein Stand ohne `restore` zurückgespielt (VM-Sicherung, Volumes von
  Hand), erkennt Data das beim Start: Es meldet sich nicht bereit, beantwortet
  nur die Gesundheitsabfragen und schreibt ins Protokoll „Datenstand älter als
  das Löschjournal (z. B. nach Rückspielen einer VM-Sicherung). Ausführen:
  papaia-ctl recover-snapshot“. Führen Sie dann `papaia-ctl recover-snapshot`
  aus und prüfen Sie mit `papaia-ctl doctor`. Data spielt das Journal nie aus
  eigenem Antrieb ein.
- Ist das Sicherungsziel beim Start nicht erreichbar und die lokale Kopie auf
  Stand, läuft Data vorläufig (`degraded`) und prüft alle 15 Minuten erneut.
