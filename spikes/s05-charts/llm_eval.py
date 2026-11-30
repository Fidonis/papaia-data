"""S5 part 3: do local models hit the chart subset? 100 questions, at most 2 corrections.

The model sees the dataset schema (names and types, no rows) and the question,
and answers with one JSON object in the subset. The server validates it; on a
violation the model gets the validation messages and may correct twice.
Threshold: 95 % valid specs after at most 2 corrections.

Usage: DATA_LLM_BASE_URL=... DATA_LLM_API_KEY=... DATA_LLM_MODELS=a,b \
       uv run --project ../common python llm_eval.py
Without DATA_LLM_BASE_URL the script writes the question set and stops.
"""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator
from spikecommon.llm import NOT_MEASURED, Gateway

HERE = Path(__file__).resolve().parent
SCHEMA = json.loads((HERE / "out-subset.schema.json").read_text())

DATASET = {
    "name": "verkauf",
    "columns": {"group": "nominal", "month": "temporal", "region": "nominal", "revenue": "quantitative", "qty": "quantitative", "n": "quantitative"},
}

# Own instruction text (spec 14.2: no foreign prompt texts).
SYSTEM = (
    "Du erzeugst Diagramm-Spezifikationen fuer eine feste, eingeschraenkte Grammatik. "
    "Antworte nur mit genau einem JSON-Objekt, ohne Erklaerung. Erlaubte Schluessel oben: title, description, "
    "width, height, mark, encoding, transform. Marken: bar, line, area, point, boxplot, rect, tick. "
    "Felder nur aus dem Schema. Keine Daten, keine Adressen, keine Ausdruecke, keine params."
)

MEASURES = [("Umsatz", "revenue", "sum"), ("Menge", "qty", "sum"), ("Durchschnittsumsatz", "revenue", "mean"), ("Anzahl Belege", "n", "sum")]
DIMS = [("je Warengruppe", "group"), ("je Region", "region"), ("im Zeitverlauf nach Monat", "month"), ("je Warengruppe und Region", "group+region")]
KINDS = ["als Balkendiagramm", "als Linie", "als Flaeche", "als Wärmekarte", "als Punktdiagramm", "", "als Verteilung"]


def questions() -> list[str]:
    out = [f"Zeige {m[0]} {d[0]} {k}".strip() for m, d, k in itertools.product(MEASURES, DIMS, KINDS)]
    out += [f"Show {m[0].lower()} by {d[1]}" for m, d in itertools.product(MEASURES, DIMS)]
    return out[:100]


def extract_json(text: str) -> object:
    match = re.search(r"\{.*\}", text, re.S)
    return json.loads(match.group(0)) if match else None


def main() -> None:
    qs = questions()
    (HERE / "out-questions.json").write_text(json.dumps(qs, ensure_ascii=False, indent=1))
    gw = Gateway.from_env()
    if gw is None:
        print(json.dumps({**NOT_MEASURED, "questions": len(qs), "threshold": ">= 95 % valid after <= 2 corrections"}, ensure_ascii=False, indent=2))
        return
    validator = Draft202012Validator(SCHEMA)
    report = {}
    for model in gw.models:
        valid = 0
        corrections_used = []
        for q in qs:
            messages = [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps({"schema": DATASET, "frage": q}, ensure_ascii=False)},
            ]
            ok = False
            for attempt in range(3):
                answer, _ = gw.chat(model, messages)
                try:
                    spec = extract_json(answer)
                    errors = [e.message for e in validator.iter_errors(spec)] if spec is not None else ["kein JSON"]
                except json.JSONDecodeError as exc:
                    errors = [f"JSON ungueltig: {exc.msg}"]
                if not errors:
                    ok = True
                    corrections_used.append(attempt)
                    break
                messages += [{"role": "assistant", "content": answer}, {"role": "user", "content": "Pruefung fehlgeschlagen: " + "; ".join(errors[:5])}]
            valid += ok
        report[model] = {"valid": valid, "total": len(qs), "share": valid / len(qs), "passed": valid / len(qs) >= 0.95, "corrections_histogram": {i: corrections_used.count(i) for i in range(3)}}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
