"""The protection settings of the sources in working memory, for the tests.

Same contract as `PostgresLimitStore` (`test_source_protection.py` runs the
store cases against both): one setting per catalog id, the last save wins.
"""

from __future__ import annotations

from papaia_data.sources.protection import SourceSetting


class MemoryLimitStore:
    def __init__(self, saved: dict[str, SourceSetting] | None = None) -> None:
        self.saved: dict[str, SourceSetting] = dict(saved or {})
        self.fail = False

    async def load(self) -> dict[str, SourceSetting]:
        return dict(self.saved)

    async def save(self, entry_id: str, setting: SourceSetting) -> None:
        if self.fail:
            raise ConnectionError("data-db not reachable")
        self.saved[entry_id] = setting
