# MP-S5 — Diagramm-Teilmenge unter strenger Content Security Policy

**Datum:** 18.11.2026 · **Rechner:** Entwicklungsrechner (macOS, arm64) · Node 26.7.0, Chrome 157.0.8103.79 · vega 6.4.0, vega-lite 6.5.0, vega-interpreter 2.3.2, esbuild 0.28.2 (alle BSD-3-Clause oder MIT; 108 npm-Pakete, 0 außerhalb der Liste, `node licenses.mjs`).

## Befehle und Rohdaten (in `spikes/s05-charts`)

| Teil | Befehl | Rohdaten |
|---|---|---|
| Rendern, Nachbau in Node | `npm run -s render` | `docs/m0/raw/s05-render.json` |
| Schemaprüfung, Negativsammlung | `uv run --project ../common python check_specs.py` | `docs/m0/raw/s05-negative.json` |
| Rendern im Browser unter Policy | `./browser_test.sh` | `docs/m0/raw/s05-browser.json` |
| Modelle treffen die Teilmenge | `uv run --project ../common python llm_eval.py` | `docs/m0/raw/s05-llm.json` (nur Fragenliste) |

## Ergebnisse

| Messgröße | Wert | Schwelle | Ergebnis |
|---|---|---|---|
| Diagrammarten gerendert, Chrome, Policy ohne `unsafe-eval` und ohne `unsafe-inline` | 9/9, 0 Verstöße gegen die Policy | Rendern ohne `unsafe-eval` | **bestanden** |
| Gegenprobe ohne Interpreter | 0/9, Verstoß `script-src eval` | muss scheitern | wie erwartet |
| Diagrammarten gerendert, Node mit `--disallow-code-generation-from-strings` | 9/9; SVG ohne externe Verweise | — | bestanden (Nachbau) |
| Negativsammlung | 64/64 abgewiesen | AR-18: ≥ 50, alle abgewiesen | **bestanden** |
| Positivbeispiele angenommen | 9/9 | — | bestanden |
| Gültige Spezifikationen lokaler Modelle nach ≤ 2 Korrekturen, 100 Fragen | — | ≥ 95 % | **vorbereitet, nicht gemessen** |

Diagrammarten: Balken, gruppierte Balken, Linie mit Punkten, gestapelte Fläche, Streuung mit Tooltip, Histogramm, Boxplot, Wärmekarte, Balken mit Filter.

Die Negativsammlung umfasst: Datenadressen (http, Metadatendienst, file, data, protokollrelativ, Pfad), eingebettete und benannte Daten, entferntes Schema, `href`/`url`-Kanäle, Bild-, Text- und Geo-Marken, Ausdrücke in Transform, Filter, Achsen, Skalen, Bedingungen, Parameter und Signale, Markup und Adressen in Titeln, zusammengesetzte Ansichten (Layer, Facet, Repeat, Concat), Projektion, Container-Breite, Größengrenzen.

## Einordnung

- Der Ausdrucks-Interpreter ist Pflicht: Ohne ihn erzeugt der Renderer Code aus Zeichenketten, was die Policy blockiert.
- Die Prüfung läuft serverseitig in Python. Ein Prüfer, der Code aus dem Schema erzeugt, ist im Browser unter dieser Policy nicht nutzbar (in Node beobachtet: Abbruch mit `EvalError`), also auch kein Kandidat für eine Prüfung in der Konsole.
- Der Renderer zeichnet auf Canvas. SVG setzt `style`-Attribute, die `style-src 'self'` sperren würde; nicht weiter untersucht.
- Modellteil: Fragen, Anweisung, Prüf- und Korrekturschleife sind fertig; ohne Schlüssel für den Sprachmodell-Zugang gibt es keinen Messwert (Braucht die Produktverantwortung).

## Entscheidung

Keine Rückfallstufe; Teilmenge und Interpreter festgeschrieben in ADR 0007 (Proposed). Der Modellteil bleibt offen, bis gemessen.
