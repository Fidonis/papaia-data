"""Sources of Data: catalog entries reached with the exchanged token of the person.

`SourceCatalog` lists what `services.json` offers, `SourceGateway` runs one
reading tool of an entry as the calling person (d&a 1.5, F-D05). The reference
sources build on the gateway: `PaperlessReader` counts documents of the archive
(DAT-10), `QdrantReader` entries of the collections (DAT-11), each `Count`
with its `Provenance`. `Readings` records the evidence of every reading, so each
number names it, and keeps no result (F-D08, F-D09).
"""

from papaia_data.sources.catalog import Source, SourceCatalog
from papaia_data.sources.errors import SourceError
from papaia_data.sources.evidence import Evidence, EvidenceStore, Readings
from papaia_data.sources.gateway import PersonTokens, Reading, SourceGateway
from papaia_data.sources.mcp import McpTransport, ToolResult
from papaia_data.sources.paperless import PAGE_SIZE, PaperlessReader
from papaia_data.sources.qdrant import QdrantReader
from papaia_data.sources.results import ROW_LIMIT, Count, Group, Provenance

__all__ = [
    "PAGE_SIZE",
    "ROW_LIMIT",
    "Count",
    "Evidence",
    "EvidenceStore",
    "Group",
    "McpTransport",
    "PaperlessReader",
    "PersonTokens",
    "Provenance",
    "QdrantReader",
    "Reading",
    "Readings",
    "Source",
    "SourceCatalog",
    "SourceError",
    "SourceGateway",
    "ToolResult",
]
