# Vorschlag an Flow: Weiterleitungen beim Start prüfen

> **Nicht weiter verfolgt:** Der Vorschlag gehört zu ADR 0010, die durch ADR 0020 abgelöst ist. Das erste Release nutzt keine Weiterleitungen von `flow-egress`. Der Befund selbst bleibt für Flow gültig.

**Betrifft:** `packages/flow-services/src/papaia_flow_services/egress.py` (Stand `1b775d5`), Patch `0001-egress-forward-config-check.patch`.
**Gefunden in:** Spike S14 des Moduls Analyse und Vorhersage (MP-S14).

## Befund

Fehlt in einem Eintrag unter `forwards` das Feld `connection`, startet `flow-egress` ohne Meldung und lauscht. Erst beim ersten Verbindungsaufbau bricht der Handler mit `KeyError: 'connection'` ab (`Unhandled exception in client_connected_cb`). Der Client sieht nur „server closed the connection unexpectedly“, das Protokoll auf stdout enthält keine Zeile.

## Vorschlag

Beim Start jede Weiterleitung auf `connection`, `listen_port`, `host`, `port` prüfen und mit klarer Meldung abbrechen (Patch). Die Datei wird in Flow von `flow-control` geschrieben, dort tritt der Fehler also kaum auf. Er trifft aber jede handgeschriebene Konfiguration, und „laut scheitern beim Start“ passt zu „fail closed“.

## Wirkung für das Modul

Keine Abhängigkeit; das Modul schreibt das Feld in seiner eigenen Konfiguration.
