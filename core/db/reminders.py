"""Repository handling user reminders and recurring broadcast schedules."""

from __future__ import annotations

from datetime import UTC, datetime

from core.db.base import BaseRepository
from core.db.models import ReminderRecord

_COLUMNS = (
    "id, user_id, guild_id, channel_id, message, remind_at, created_at, repeat_interval_seconds"
)


class ReminderRepository(BaseRepository):
    """Repository handling scheduled reminders and recurring messages."""

    __slots__ = ()

    async def create_reminder(
        self,
        user_id: int,
        guild_id: int | None,
        channel_id: int | None,
        message: str,
        remind_at: datetime,
        repeat_interval_seconds: int | None = None,
    ) -> ReminderRecord:
        """Schedule a new user reminder or recurring broadcast."""
        async with self.db.write() as conn:
            cursor = await conn.execute(
                f"""
                INSERT INTO reminders (
                    user_id, guild_id, channel_id, message, remind_at, created_at,
                    repeat_interval_seconds
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                RETURNING {_COLUMNS}
                """,
                (
                    user_id,
                    guild_id,
                    channel_id,
                    message,
                    remind_at.isoformat(),
                    datetime.now(UTC).isoformat(),
                    repeat_interval_seconds,
                ),
            )
            row = await cursor.fetchone()
        assert row is not None
        return ReminderRecord.model_validate(dict(row))

    async def get_due_reminders(self, now: datetime) -> list[ReminderRecord]:
        """Fetch all reminders whose expiration timestamp has passed."""
        async with self.db.read() as conn:
            cursor = await conn.execute(
                f"SELECT {_COLUMNS} FROM reminders WHERE remind_at <= ? ORDER BY remind_at ASC",
                (now.isoformat(),),
            )
            rows = await cursor.fetchall()
        return [ReminderRecord.model_validate(dict(row)) for row in rows]

    async def get_user_reminders(self, user_id: int) -> list[ReminderRecord]:
        """Fetch all active reminders created by a specific user."""
        async with self.db.read() as conn:
            cursor = await conn.execute(
                f"SELECT {_COLUMNS} FROM reminders WHERE user_id = ? ORDER BY remind_at ASC",
                (user_id,),
            )
            rows = await cursor.fetchall()
        return [ReminderRecord.model_validate(dict(row)) for row in rows]

    async def count_user_reminders(self, user_id: int) -> int:
        """Number of reminders and recurring schedules a user currently has pending."""
        async with self.db.read() as conn:
            cursor = await conn.execute(
                "SELECT COUNT(*) AS total FROM reminders WHERE user_id = ?", (user_id,)
            )
            row = await cursor.fetchone()
        return int(row["total"]) if row else 0

    async def get_reminder(self, reminder_id: int) -> ReminderRecord | None:
        """Fetch a specific reminder by ID."""
        async with self.db.read() as conn:
            cursor = await conn.execute(
                f"SELECT {_COLUMNS} FROM reminders WHERE id = ?", (reminder_id,)
            )
            row = await cursor.fetchone()
        return ReminderRecord.model_validate(dict(row)) if row else None

    async def update_remind_at(self, reminder_id: int, new_remind_at: datetime) -> bool:
        """Update remind_at timestamp for recurring schedules."""
        async with self.db.write() as conn:
            cursor = await conn.execute(
                "UPDATE reminders SET remind_at = ? WHERE id = ?",
                (new_remind_at.isoformat(), reminder_id),
            )
            return cursor.rowcount > 0

    async def delete_reminder(self, reminder_id: int, user_id: int | None = None) -> bool:
        """Delete a reminder by ID, optionally scoped to a user."""
        async with self.db.write() as conn:
            if user_id is not None:
                cursor = await conn.execute(
                    "DELETE FROM reminders WHERE id = ? AND user_id = ?",
                    (reminder_id, user_id),
                )
            else:
                cursor = await conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            return cursor.rowcount > 0
