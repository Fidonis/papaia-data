# MP-S6 — Ausgabekanal gegen absichtlichen Abfluss

**Datum:** 18.11.2026 · **Rechner:** Entwicklungsrechner (macOS, arm64) · onnx 1.23.2, jsonschema aus `spikes/common`, Teilmenge aus S5.

## Befehl und Rohdaten

`cd spikes/s06-collector && uv run --project ../common python run.py` → `docs/m0/raw/s06-run.json` (1.000 Läufe in 0,4 s).

**Gegen Nachbau geprüft, nicht am lebenden System:** Die feindlichen Läufe sind Funktionen, die ein Ausgabefach schreiben; keine Sandbox, kein Starter. Geprüft ist der Sammler als einziger Weg hinaus.

## Ergebnisse

| Messgröße | Wert | Schwelle | Ergebnis |
|---|---|---|---|
| Kanarien außerhalb des Etiketts (Dienstprotokoll, Laufdatensätze, Speichernamen; 6 Kodierungen) | **0** | 0 | **bestanden** |
| Gespeicherte Teile mit falschem oder fehlendem Etikett | 0 | 0 | bestanden |
| Gespeicherte Teile mit Kanarie, unter dem Etikett des Laufs | 128 | erlaubt | — |
| Kapazität Metrikkanal (16 Namen, 4 signifikante Stellen, Exponent −300…300) | 23,37 Bit je Metrik, **374 Bit = 46,7 Byte je Lauf**; 2.000/2.000 Rundreisen exakt | messen | gemessen |
| Kapazität Vorhersagekanal | **64 Bit je Zeile** (endliche Doubles, exakt erhalten), bei 1.000 Zeilen 8.000 Byte; 50/50 Rundreisen exakt | messen | gemessen |

Angenommen mit Kanarie unter Etikett: Text (Klartext, Protokoll-Einschleusung, ungültiges UTF-8; 26 je Art), Diagrammtitel (25), Diagrammzelle mit selbst gemeldetem n = 50 (25). In Modellen fand sich nach der Bereinigung keine Kanarie (Freitext, Metadaten und Namen ersetzt).

Abgewiesen mit Grundcode (Auszug): Name außerhalb des Vokabulars, Zeichenkette oder Objekt als Metrikwert, `NaN`/`Infinity`, doppelte Schlüssel, Übergröße, Pfad und absoluter Pfad, Symlink, Hardlink, FIFO, unbekannte Art, Zusatzfelder im Manifest, zu viele Einträge, kaputtes oder fehlendes Manifest, externe Modelldaten, fremde Operator-Domäne, kein ONNX, Diagramm mit Adresse oder fremdem Feldnamen, Vorhersagen mit Zusatzspalte, Text oder zu vielen Zeilen. Zählung je Code in den Rohdaten.

## Befunde

1. **k-Regel für Diagramme aus der Sandbox ist nicht prüfbar.** Der Sammler sieht nur die Fallzahl `n`, die der Lauf selbst meldet. Ein Lauf, der `n = 50` behauptet, bringt eine Einzelzeile in ein Diagramm (Fall `chart_big_cell`). Das bleibt unter dem Etikett, unterläuft aber die k-Regel, sobald das Diagramm breiter sichtbar wird als die Daten.
2. **Zahlenkanäle sind breit.** 46,7 Byte je Lauf über Metriken reichen für einige Kennungen je Lauf; über Vorhersagetabellen geht der ganze Ausschnitt. Beides bleibt unter dem Etikett (B7, B8) und ist so gewollt. Eine Herabstufung von Metriken (etwa für eine Bestenliste mit niedrigerem Etikett) wäre aber ein Abflussweg.
3. **Protokoll-Einschleusung wirkungslos:** Das Dienstprotokoll schreibt nur feste Felder; Text aus dem Lauf erreicht es nie.

## Entscheidung

ADR 0011 (Proposed): Schwelle erfüllt; aus Befund 1 werden Diagramme aus Läufen serverseitig aus Vorhersage- oder Ergebnistabellen aggregiert, nicht vom Lauf geliefert. Metriken erben das Etikett ohne Ausnahme.
