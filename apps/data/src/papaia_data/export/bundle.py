"""CSV export of one analysis version (DAT-35; d&a 1.14 F-D14).

A ZIP with two files, made in memory from a fresh execution and never stored:

- `daten.csv`: UTF-8 with BOM, separator `;`, one row per metric and value
  of the dimension (or `gesamt`), with the review status of the metric
  version. A cell that a spreadsheet would read as a formula is prefixed
  with `'`, so a name from a source never runs as a formula.
- `nachweis.txt`: analysis and metric versions, review status, data class,
  sources with version and time of reading, person and time of the export.

A metric version that is not reviewed is marked `ungeprüft` in both files.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from papaia_data.archive.execution import MetricResult
from papaia_data.archive.report import TOTAL, UNNAMED, iso
from papaia_data.definitions.model import REVIEWED, Version

DATA_FILE: Final = "daten.csv"
PROOF_FILE: Final = "nachweis.txt"
UNREVIEWED: Final = "ungeprüft"
_SHOWN_REVIEWED: Final = "geprüft"
_FORMULA: Final = ("=", "+", "-", "@", "\t", "\r")
# A fixed time for the entries of the archive: equal content, equal bytes.
_ENTRY_TIME: Final = (1980, 1, 1, 0, 0, 0)


def _cell(value: str) -> str:
    return f"'{value}" if value.startswith(_FORMULA) else value


def review(metric: Version) -> str:
    return _SHOWN_REVIEWED if metric.status == REVIEWED else UNREVIEWED


@dataclass(frozen=True)
class Bundle:
    """The export of one analysis version as the acting person sees it now."""

    analysis: Version
    results: tuple[MetricResult, ...]
    sub: str
    made_at: datetime

    def rows(self) -> list[list[str]]:
        dimension = next((r.dimension for r in self.results if r.dimension), None)
        rows = [["Kennzahl", "Version", "Prüfstatus", dimension or "Dimension", "Wert"]]
        for result in self.results:
            metric, count = result.metric, result.count
            lead = [_cell(metric.content["title"]), str(metric.version), review(metric)]
            if count.dimension is None:
                rows.append([*lead, TOTAL, str(count.total)])
                continue
            for group in count.groups:
                name = group.value if group.value is not None else UNNAMED
                rows.append([*lead, _cell(name), str(group.count)])
        return rows

    def csv(self) -> bytes:
        text = io.StringIO(newline="")
        writer = csv.writer(text, delimiter=";", lineterminator="\r\n")
        writer.writerows(self.rows())
        return text.getvalue().encode("utf-8-sig")

    def proof(self) -> bytes:
        analysis = self.analysis
        lines = [
            f"Auswertung: {analysis.id}, Version {analysis.version}",
            f"Titel: {analysis.content['title']}",
            f"Datenklasse: {analysis.data_class}",
            f"Exportiert von: {self.sub}",
            f"Exportiert am: {iso(self.made_at)}",
        ]
        if any(r.metric.status != REVIEWED for r in self.results):
            lines.append(f"Hinweis: {UNREVIEWED} – mindestens eine Kennzahl ist nicht geprüft.")
        for result in self.results:
            metric, dataset = result.metric, result.dataset
            provenance = result.count.provenance
            filters = json.dumps(list(result.filters), ensure_ascii=False, sort_keys=True)
            lines += [
                "",
                f"Kennzahl: {metric.id}, Version {metric.version} – {metric.content['title']}",
                f"Prüfstatus: {review(metric)}",
                f"Datensatz: {dataset.id}, Version {dataset.version}",
                f"Dimension: {result.dimension or '–'}; Filter: {filters}",
                f"Quelle: {provenance.catalog_id}, Version {provenance.entry_version}, "
                f"{provenance.content_hash}",
                f"Aufruf: {', '.join(provenance.operations)} ({provenance.calls} Aufrufe)",
                f"Stand: {iso(provenance.as_of)}",
            ]
        lines += [
            "",
            "Die Zahlen wurden für diesen Export frisch mit den Rechten der exportierenden "
            "Person gelesen. Sie zeigen deren Sicht zum angegebenen Stand.",
        ]
        return ("\r\n".join(lines) + "\r\n").encode("utf-8")

    def zip(self) -> bytes:
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name, content in ((DATA_FILE, self.csv()), (PROOF_FILE, self.proof())):
                entry = zipfile.ZipInfo(name, _ENTRY_TIME)
                bundle.writestr(entry, content, compress_type=zipfile.ZIP_DEFLATED)
        return archive.getvalue()
