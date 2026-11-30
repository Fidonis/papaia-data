# S5 — Diagramm-Teilmenge unter strenger Content Security Policy

**Frage (Heft 16.1):** Trägt die Diagramm-Teilmenge unter strenger Content Security Policy, und treffen lokale Modelle sie?
**Schwelle:** Rendern ohne `unsafe-eval`; 95 % gültige Spezifikationen nach höchstens 2 Korrekturen über 100 Fragen. Dazu AR-18: Negativsammlung von mindestens 50 Spezifikationen wird abgewiesen.
**Rückfallstufe:** feste Diagrammarten mit Parametern; anderer Renderer.

## Aufbau

| Datei | Zweck |
|---|---|
| `subset.mjs` | Teilmenge als JSON Schema (2020-12): jedes Objekt geschlossen, keine Daten, keine Adressen, keine Ausdrücke, keine Parameter; Texte ohne Markup und Adressschema. Daten hängt der Server an. |
| `check_specs.py` | Serverseitige Schemaprüfung (Python, `jsonschema`): 9 Positivbeispiele, 64 Negativfälle. |
| `render.mjs` | Rendern zu SVG in Node mit `--disallow-code-generation-from-strings` (Nachbau der Policy). |
| `compile.mjs`, `web/main.js`, `serve_csp.py`, `browser_test.sh` | Browserprobe: Chrome ohne Oberfläche gegen einen lokalen Server (127.0.0.1) mit `Content-Security-Policy: default-src 'none'; script-src 'self'; …`, eigenes Wegwerfprofil. Einmal mit Ausdrucks-Interpreter, einmal ohne als Gegenprobe. |
| `llm_eval.py` | 100 Fragen gegen lokale Modelle über den Sprachmodell-Zugang, bis zu 2 Korrekturen mit den Prüfmeldungen. Eigene Anweisung. |
| `licenses.mjs` | Lizenzprüfung aller npm-Pakete gegen die Liste des Repos (108 Pakete: MIT 45, BSD-3-Clause 34, ISC 27, Unlicense 1, 0BSD 1; vollständige Liste: `node licenses.mjs`). |

## Nachstellen

```sh
cd spikes/s05-charts
npm ci
npm run -s render > ../../docs/m0/raw/s05-render.json
uv run --project ../common python check_specs.py > ../../docs/m0/raw/s05-negative.json
./browser_test.sh > ../../docs/m0/raw/s05-browser.json
DATA_LLM_BASE_URL=… DATA_LLM_API_KEY=… DATA_LLM_MODELS=… uv run --project ../common python llm_eval.py
```

## Ergebnis

Rendern ohne `unsafe-eval` im Browser: bestanden (9/9). Negativsammlung: 64/64 abgewiesen. Modellteil: **vorbereitet, nicht gemessen** (kein Schlüssel für den Sprachmodell-Zugang). Rückfallstufe nicht gezogen. Einzelheiten `docs/m0/MP-S5.md`, ADR 0007.
