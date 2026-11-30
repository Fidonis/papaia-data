# S6 — Ausgabekanal gegen absichtlichen Abfluss

**Frage (Heft 16.1):** Hält der Ausgabekanal gegen absichtlichen Abfluss?
**Schwelle:** 1.000 feindliche Läufe: 0 Kanarienzeilen außerhalb des Etiketts; Kapazität des Zahlenkanals gemessen.
**Rückfallstufe:** Metriken auf festen Satz; Diagramme nur aus serverseitigen Aggregaten.

## Aufbau

- `collector.py`: Sammler nach Heft 11.3. Manifest mit Einträgen `{kind, file}`; nur die fünf Arten; nur reguläre Dateien ohne Verweise (kein Symlink, kein Hardlink, kein FIFO, `O_NOFOLLOW`), Namen aus engem Zeichensatz, Größengrenzen. Metriken aus geschlossenem Vokabular (16 Namen), endliche Zahlen, auf 4 signifikante Stellen gerundet. ONNX: Prüfung, Operator- und Domänen-Erlaubnisliste, keine externen Daten, keine lokalen Funktionen, keine Untergraphen; Freitext und Namen ersetzt. Diagramm: Teilmenge aus S5, Zeilen mit Spalten aus dem Schema, Zellen unter k = 5 verworfen. Vorhersagen: festes Schema, höchstens so viele Zeilen wie die Eingabe. Text: 64 KiB, Steuer- und Richtungszeichen ersetzt. Angenommenes liegt unter seinem SHA-256 mit dem Etikett des Laufs; Dateinamen werden verworfen. Dienstprotokoll und Laufdatensatz enthalten nur Art, Hash, Größe und Grundcodes.
- `hostile.py`: 39 Angriffsarten über alle fünf Arten und ihre Ränder (Namen, Pfade, Verweise, Größen, Kodierungen, Protokoll-Einschleusung, Modell-Metadaten und externe Daten, Diagramm-Adressen und kleine Zellen, Zahlenkodierung).
- `run.py`: 1.000 Läufe reihum über die Angriffsarten, Etiketten reihum. Danach Suche nach den Kanarien jedes Laufs in sechs Kodierungen (roh, klein, Base64, Hex, rückwärts, Base32) in allem ohne Etikett: Dienstprotokoll, Laufdatensätze, Namen im Speicher. Dazu die Kapazität von Metrik- und Vorhersagekanal per Rundreise.

Die Sandbox selbst ist nicht beteiligt: Die Läufe sind Python-Funktionen, die ein Ausgabefach schreiben. Geprüft ist der Sammler.

## Nachstellen

```sh
cd spikes/s06-collector
uv run --project ../common python run.py > ../../docs/m0/raw/s06-run.json
```

Braucht Node für das Schema aus `../s05-charts/subset.mjs`.

## Ergebnis

0 Kanarien außerhalb des Etiketts, 0 Etikettfehler — **bestanden**. Metrikkanal 46,7 Byte je Lauf, Vorhersagekanal 64 Bit je Zeile. Teil „Diagramme nur aus serverseitigen Aggregaten“ der Rückfallstufe wird trotzdem empfohlen (ADR 0011). Einzelheiten `docs/m0/MP-S6.md`.
