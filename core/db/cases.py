"""Repository handling sequential moderation case records."""

from __future__ import annotations

from datetime import UTC, datetime

from core.db.base import BaseRepository
from core.db.models import CaseAction, ModCase

_COLUMNS = (
    "id, guild_id, case_number, action, user_id, moderator_id, reason, message_id, created_at"
)


class CaseRepository(BaseRepository):
    """Repository handling sequential moderation case records."""

    __slots__ = ()

    async def create_case(
        self,
        guild_id: int,
        action: CaseAction | str,
        user_id: int,
        moderator_id: int,
        reason: str = "Not specified",
        message_id: int | None = None,
    ) -> ModCase:
        """Create a new sequentially numbered moderation case atomically."""
        action_clean = CaseAction(str(action).lower())

        async with self.db.write() as conn:
            cursor = await conn.execute(
                f"""
                INSERT INTO mod_cases
                (guild_id, case_number, action, user_id, moderator_id,
                 reason, message_id, created_at)
                VALUES (
                    ?,
                    (SELECT COALESCE(MAX(case_number), 0) + 1 FROM mod_cases WHERE guild_id = ?),
                    ?, ?, ?, ?, ?, ?
                )
                RETURNING {_COLUMNS}
                """,
                (
                    guild_id,
                    guild_id,
                    action_clean.value,
                    user_id,
                    moderator_id,
                    reason,
                    message_id,
                    datetime.now(UTC).isoformat(),
                ),
            )
            row = await cursor.fetchone()

        assert row is not None
        return ModCase.model_validate(dict(row))

    async def get_case(self, guild_id: int, case_number: int) -> ModCase | None:
        """Fetch a specific moderation case by guild and case number."""
        async with self.db.read() as conn:
            cursor = await conn.execute(
                f"SELECT {_COLUMNS} FROM mod_cases WHERE guild_id = ? AND case_number = ?",
                (guild_id, case_number),
            )
            row = await cursor.fetchone()
        return ModCase.model_validate(dict(row)) if row else None

    async def get_cases_for_user(self, guild_id: int, user_id: int) -> list[ModCase]:
        """Fetch all moderation cases for a specific user ordered by case number descending."""
        async with self.db.read() as conn:
            cursor = await conn.execute(
                f"""
                SELECT {_COLUMNS} FROM mod_cases
                WHERE guild_id = ? AND user_id = ?
                ORDER BY case_number DESC
                """,
                (guild_id, user_id),
            )
            rows = await cursor.fetchall()
        return [ModCase.model_validate(dict(row)) for row in rows]

    async def update_reason(self, guild_id: int, case_number: int, reason: str) -> bool:
        """Update the reason for an existing moderation case."""
        async with self.db.write() as conn:
            cursor = await conn.execute(
                "UPDATE mod_cases SET reason = ? WHERE guild_id = ? AND case_number = ?",
                (reason, guild_id, case_number),
            )
            return cursor.rowcount > 0

    async def update_message_id(self, guild_id: int, case_number: int, message_id: int) -> None:
        """Record the Discord audit log message ID associated with a case card."""
        async with self.db.write() as conn:
            await conn.execute(
                "UPDATE mod_cases SET message_id = ? WHERE guild_id = ? AND case_number = ?",
                (message_id, guild_id, case_number),
            )
