"""Repository for the bot's rotating presence statuses (owner-editable, persisted)."""

from __future__ import annotations

from core.db.base import BaseRepository


class StatusRepository(BaseRepository):
    """Persisted list of rotating presence statuses."""

    __slots__ = ()

    async def get_all(self) -> list[str]:
        """Every configured status, oldest first."""
        async with self.db.read() as conn:
            cursor = await conn.execute("SELECT text FROM bot_statuses ORDER BY rowid ASC")
            rows = await cursor.fetchall()
        return [row["text"] for row in rows]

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

    async def add(self, text: str) -> bool:
        """Add a status; returns False when it already exists."""
        async with self.db.write() as conn:
            cursor = await conn.execute(
                "INSERT OR IGNORE INTO bot_statuses (text) VALUES (?)", (text,)
            )
            return cursor.rowcount > 0

    async def remove(self, text: str) -> bool:
        """Remove a status; returns False when it was not present."""
        async with self.db.write() as conn:
            cursor = await conn.execute("DELETE FROM bot_statuses WHERE text = ?", (text,))
            return cursor.rowcount > 0
