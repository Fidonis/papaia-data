"""S10: evaluate the questionnaire against key.json.

Input: CSV with person,report,a,b,c (a in ja|vorsicht|nein, b a number or
empty). Output: JSON with correct answers per person, the threshold verdict and
per-report error counts, so weak reports can be found.
Usage: python3 evaluate.py answers.csv
"""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
NEEDED = 8
REPORTS = 10
PERSONS = 5


def main() -> None:
    key = json.loads((HERE / "key.json").read_text())
    per_person: dict[str, int] = defaultdict(int)
    seen: dict[str, set[str]] = defaultdict(set)
    errors_per_report: dict[str, int] = defaultdict(int)
    b_ok: dict[str, int] = defaultdict(int)
    with open(sys.argv[1], newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            person, rep = row["person"].strip(), row["report"].strip()
            if rep in seen[person]:
                raise SystemExit(f"duplicate answer {person} {rep}")
            seen[person].add(rep)
            if row["a"].strip().lower() == key[rep]["use"]:
                per_person[person] += 1
            else:
                errors_per_report[rep] += 1
            want = key[rep]["hits_per_100"]
            got = row["b"].strip()
            if (want is None and got in ("", "steht nicht drin")) or (want is not None and got == str(want)):
                b_ok[person] += 1
    incomplete = [p for p, r in seen.items() if len(r) != REPORTS]
    passed = len(per_person) >= PERSONS and not incomplete and all(v >= NEEDED for v in per_person.values())
    print(json.dumps({
        "persons": len(seen), "incomplete": incomplete,
        "correct_per_person": dict(per_person), "comparison_figure_read_correctly": dict(b_ok),
        "errors_per_report": dict(sorted(errors_per_report.items())),
        "threshold": f">= {NEEDED} of {REPORTS} per person, {PERSONS} persons", "passed": passed,
    }, indent=2))


if __name__ == "__main__":
    main()
