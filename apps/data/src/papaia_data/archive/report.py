"""Content of the proof report (d&a 1.13, F-D13).

The report states what a reader needs to check a number without Data: the
result table, the call that produced it (tools, dimension, filters), the
source with its version and the time of reading, the review status of every
metric version, the data class, the metric and analysis versions, the acting
person and the time of the report. It holds counts and names the person may
see, nothing else of the source, and never a token.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from papaia_data.archive.execution import MetricResult
from papaia_data.archive.pdf import Line, render
from papaia_data.definitions.model import Version

UNNAMED: Final = "(ohne sichtbaren Namen)"
TOTAL: Final = "gesamt"
_COLUMN: Final = 32
_VALUE: Final = 12


def iso(moment: datetime) -> str:
    """UTC with milliseconds, as every time of Data's answers and audit rows."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _cell(text: str) -> str:
    return text if len(text) <= _COLUMN else text[: _COLUMN - 1] + "…"


@dataclass(frozen=True)
class Report:
    """One proof report of one analysis version, as it is written to the archive."""

    title: str
    analysis: Version
    results: tuple[MetricResult, ...]
    target: str
    sub: str
    display_name: str | None
    made_at: datetime

    def lines(self) -> list[Line]:
        analysis = self.analysis
        person = f"{self.display_name} ({self.sub})" if self.display_name else self.sub
        lines: list[Line] = [
            ("Auswertung", "heading"),
            (f"Auswertung: {analysis.id}, Version {analysis.version}", "text"),
            (f"Titel der Auswertung: {analysis.content['title']}", "text"),
            (f"Datenklasse: {analysis.data_class}", "text"),
            (f"Handelnde Person: {person}", "text"),
            (f"Erstellt: {iso(self.made_at)}", "text"),
            (f"Ziel: {self.target}", "text"),
            ("", "text"),
            ("Ergebnis", "heading"),
            *self._table(),
            ("", "text"),
            ("Kennzahlen und Prüfstatus", "heading"),
        ]
        for result in self.results:
            metric, dataset = result.metric, result.dataset
            lines += [
                (
                    f"Kennzahl: {metric.id}, Version {metric.version} – {metric.content['title']}",
                    "text",
                ),
                (f"Prüfstatus: {metric.status}", "text"),
                (f"Datensatz: {dataset.id}, Version {dataset.version}", "text"),
            ]
        lines += [("", "text"), ("Abfrage und Quelle", "heading")]
        for result in self.results:
            provenance = result.count.provenance
            filters = json.dumps(list(result.filters), ensure_ascii=False, sort_keys=True)
            lines += [
                (f"Kennzahl {result.metric.id}:", "text"),
                (
                    f"Aufruf: {', '.join(provenance.operations)} ({provenance.calls} Aufrufe)",
                    "text",
                ),
                (f"Dimension: {result.dimension or '–'}; Filter: {filters}", "text"),
                (
                    f"Quelle: {provenance.catalog_id}, Version {provenance.entry_version}, "
                    f"{provenance.content_hash}",
                    "text",
                ),
                (f"Stand: {iso(provenance.as_of)}", "text"),
                (f"Korrelationskennung: {provenance.correlation_id}", "text"),
            ]
        lines += [
            ("", "text"),
            (
                "Die Zahlen wurden für diesen Bericht frisch mit den Rechten der handelnden "
                "Person gelesen. Sie zeigen deren Sicht zum angegebenen Stand.",
                "text",
            ),
        ]
        return lines

    def _table(self) -> list[Line]:
        dimension = next((r.dimension for r in self.results if r.dimension), None)
        rows: list[Line] = [
            (
                f"{'Kennzahl':<{_COLUMN}} {dimension or '':<{_COLUMN}} {'Wert':>{_VALUE}}",
                "mono",
            )
        ]
        for result in self.results:
            name = _cell(result.metric.content["title"])
            count = result.count
            if count.dimension is None:
                rows.append(
                    (f"{name:<{_COLUMN}} {TOTAL:<{_COLUMN}} {count.total:>{_VALUE}}", "mono")
                )
                continue
            for group in count.groups:
                value = _cell(group.value if group.value is not None else UNNAMED)
                rows.append(
                    (f"{name:<{_COLUMN}} {value:<{_COLUMN}} {group.count:>{_VALUE}}", "mono")
                )
        return rows

    def pdf(self) -> bytes:
        return render(self.title, self.lines())
