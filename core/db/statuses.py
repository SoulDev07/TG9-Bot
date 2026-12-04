"""Repository for the bot's rotating presence statuses (owner-editable, persisted)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.db.base import BaseRepository

if TYPE_CHECKING:
    from core.db.database import DatabaseManager


class StatusRepository(BaseRepository):
    """Persisted list of rotating presence statuses."""

    __slots__ = ("_cache",)

    def __init__(self, db: DatabaseManager) -> None:
        super().__init__(db)
        self._cache: list[str] | None = None

    async def get_all(self) -> list[str]:
        """Every configured status, oldest first."""
        if self._cache is not None:
            return list(self._cache)
        async with self.db.read() as conn:
            cursor = await conn.execute("SELECT text FROM bot_statuses ORDER BY rowid ASC")
            rows = await cursor.fetchall()
        self._cache = [row["text"] for row in rows]
        return list(self._cache)

    async def seed(self, statuses: list[str]) -> None:
        """Store ``statuses`` only when none exist yet (first start, from the config file)."""
        async with self.db.write() as conn:
            cursor = await conn.execute("SELECT 1 FROM bot_statuses LIMIT 1")
            if await cursor.fetchone() is not None:
                return
            await conn.executemany(
                "INSERT OR IGNORE INTO bot_statuses (text) VALUES (?)",
                [(text,) for text in statuses],
            )
        self._cache = None

    async def add(self, text: str) -> bool:
        """Add a status; returns False when it already exists."""
        async with self.db.write() as conn:
            cursor = await conn.execute(
                "INSERT OR IGNORE INTO bot_statuses (text) VALUES (?)", (text,)
            )
            added = cursor.rowcount > 0
        if added:
            self._cache = None
        return added

    async def remove(self, text: str) -> bool:
        """Remove a status; returns False when it was not present."""
        async with self.db.write() as conn:
            cursor = await conn.execute("DELETE FROM bot_statuses WHERE text = ?", (text,))
            removed = cursor.rowcount > 0
        if removed:
            self._cache = None
        return removed
