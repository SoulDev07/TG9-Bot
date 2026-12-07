"""Repository handling member warnings, point decay, and escalation rules."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

import aiosqlite

from core.cache import BoundedTTLCache
from core.db.base import BaseRepository
from core.db.models import (
    EscalationAction,
    WarningAction,
    WarningReason,
    WarningRecord,
    WarningSettings,
)

if TYPE_CHECKING:
    from core.db.database import DatabaseManager

DEFAULT_ACTIONS: list[tuple[int, str, int | None]] = [
    (3, "timeout", 3600),
    (5, "kick", None),
    (10, "ban", None),
]

DEFAULT_REASONS: list[tuple[str, int, str]] = [
    ("spam", 1, "Unsolicited repetitive messages or advertising"),
    ("toxicity", 2, "Harassment, incivility, or offensive behavior"),
    ("hate speech", 5, "Severe hate speech, slurs, or discrimination"),
]

_WARNING_COLUMNS = (
    "id, guild_id, user_id, moderator_id, reason, points, created_at, expires_at, "
    "case_number, pardoned_at, pardoned_by"
)
_ACTIVE = "pardoned_at IS NULL AND (expires_at IS NULL OR expires_at > ?)"


class WarningRepository(BaseRepository):
    """Repository managing warnings, point values, decay intervals, and escalation actions."""

    __slots__ = ("_cache",)

    def __init__(self, db: DatabaseManager) -> None:
        super().__init__(db)
        self._cache: BoundedTTLCache[str, object] = BoundedTTLCache(maxsize=10_000, ttl=300)

    @staticmethod
    async def _is_customized(conn: aiosqlite.Connection, guild_id: int, flag: str) -> bool:
        """Whether the guild has taken ownership of its escalation actions or reasons."""
        cursor = await conn.execute(
            f"SELECT {flag} FROM warning_settings WHERE guild_id = ?", (guild_id,)
        )
        row = await cursor.fetchone()
        return bool(row[0]) if row else False

    @staticmethod
    async def _materialize_defaults(conn: aiosqlite.Connection, guild_id: int, flag: str) -> None:
        """Copy the built-in defaults into the guild's own rows before its first edit.

        After this the guild fully owns the list, so defaults can be edited or deleted like any
        other entry and an empty list stays empty.
        """
        if await WarningRepository._is_customized(conn, guild_id, flag):
            return
        await conn.execute(
            "INSERT OR IGNORE INTO warning_settings (guild_id) VALUES (?)", (guild_id,)
        )
        if flag == "actions_customized":
            await conn.executemany(
                "INSERT OR IGNORE INTO warning_actions (guild_id, points, action, duration_seconds)"
                " VALUES (?, ?, ?, ?)",
                [(guild_id, *default) for default in DEFAULT_ACTIONS],
            )
        else:
            await conn.executemany(
                "INSERT OR IGNORE INTO warning_reasons (guild_id, name, points, description)"
                " VALUES (?, ?, ?, ?)",
                [(guild_id, *default) for default in DEFAULT_REASONS],
            )
        await conn.execute(
            f"UPDATE warning_settings SET {flag} = 1 WHERE guild_id = ?", (guild_id,)
        )

    async def invalidate_guild(self, guild_id: int) -> None:
        """Drop every cached entry for a guild (used after its data is deleted)."""
        for prefix in ("warn_settings", "warn_actions", "warn_reasons"):
            self._cache.delete_sync(f"{prefix}:{guild_id}")

    async def get_settings(self, guild_id: int) -> WarningSettings:
        """Fetch warning settings for a guild or return default configuration."""
        cache_key = f"warn_settings:{guild_id}"
        bypass = self.db.is_in_write_transaction

        async def _load() -> WarningSettings:
            async with self.db.read() as conn:
                cursor = await conn.execute(
                    "SELECT guild_id, decay_days FROM warning_settings WHERE guild_id = ?",
                    (guild_id,),
                )
                row = await cursor.fetchone()
            return (
                WarningSettings.model_validate(dict(row))
                if row
                else WarningSettings(guild_id=guild_id, decay_days=30)
            )

        return await self._cache.get_or_load(  # type: ignore[return-value]
            cache_key, _load, ttl=300, bypass_cache=bypass
        )

    async def set_decay(self, guild_id: int, decay_days: int) -> None:
        """Configure warning points decay days for a guild (0 disables decay)."""
        async with self.db.write() as conn:
            await conn.execute(
                """
                INSERT INTO warning_settings (guild_id, decay_days)
                VALUES (?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    decay_days = excluded.decay_days
                """,
                (guild_id, max(0, decay_days)),
            )
            self.db.after_commit(lambda: self._cache.delete_sync(f"warn_settings:{guild_id}"))

    async def get_actions(self, guild_id: int) -> list[WarningAction]:
        """Fetch configured escalation actions ordered by point threshold ascending."""
        cache_key = f"warn_actions:{guild_id}"
        bypass = self.db.is_in_write_transaction

        async def _load() -> tuple[WarningAction, ...]:
            async with self.db.read() as conn:
                cursor = await conn.execute(
                    """
                    SELECT guild_id, points, action, duration_seconds
                    FROM warning_actions
                    WHERE guild_id = ?
                    ORDER BY points ASC
                    """,
                    (guild_id,),
                )
                rows = await cursor.fetchall()
                customized = await self._is_customized(conn, guild_id, "actions_customized")

            if customized:
                return tuple(WarningAction.model_validate(dict(row)) for row in rows)
            return tuple(
                WarningAction(
                    guild_id=guild_id,
                    points=points,
                    action=EscalationAction(action),
                    duration_seconds=duration,
                )
                for points, action, duration in DEFAULT_ACTIONS
            )

        actions = await self._cache.get_or_load(cache_key, _load, ttl=300, bypass_cache=bypass)
        return list(cast("tuple[WarningAction, ...]", actions))

    async def set_action(
        self,
        guild_id: int,
        points: int,
        action: EscalationAction | str,
        duration_seconds: int | None = None,
    ) -> None:
        """Register or update an escalation rule threshold."""
        validated = EscalationAction(str(action).lower())
        async with self.db.write() as conn:
            await self._materialize_defaults(conn, guild_id, "actions_customized")
            await conn.execute(
                """
                INSERT INTO warning_actions (guild_id, points, action, duration_seconds)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id, points) DO UPDATE SET
                    action = excluded.action,
                    duration_seconds = excluded.duration_seconds
                """,
                (guild_id, points, validated.value, duration_seconds),
            )
            self.db.after_commit(lambda: self._cache.delete_sync(f"warn_actions:{guild_id}"))

    async def delete_action(self, guild_id: int, points: int) -> bool:
        """Remove an escalation rule threshold."""
        async with self.db.write() as conn:
            await self._materialize_defaults(conn, guild_id, "actions_customized")
            cursor = await conn.execute(
                "DELETE FROM warning_actions WHERE guild_id = ? AND points = ?",
                (guild_id, points),
            )
            removed = cursor.rowcount > 0
            self.db.after_commit(lambda: self._cache.delete_sync(f"warn_actions:{guild_id}"))
        return removed

    async def get_reasons(self, guild_id: int) -> list[WarningReason]:
        """Fetch configured warning reasons with point weights."""
        cache_key = f"warn_reasons:{guild_id}"
        bypass = self.db.is_in_write_transaction

        async def _load() -> tuple[WarningReason, ...]:
            async with self.db.read() as conn:
                cursor = await conn.execute(
                    """
                    SELECT guild_id, name, points, description
                    FROM warning_reasons
                    WHERE guild_id = ?
                    ORDER BY points ASC, name ASC
                    """,
                    (guild_id,),
                )
                rows = await cursor.fetchall()
                customized = await self._is_customized(conn, guild_id, "reasons_customized")

            if customized:
                return tuple(WarningReason.model_validate(dict(row)) for row in rows)
            return tuple(
                WarningReason(guild_id=guild_id, name=name, points=points, description=description)
                for name, points, description in DEFAULT_REASONS
            )

        reasons = await self._cache.get_or_load(cache_key, _load, ttl=300, bypass_cache=bypass)
        return list(cast("tuple[WarningReason, ...]", reasons))

    async def get_reason(self, guild_id: int, name: str) -> WarningReason | None:
        """Find a warning reason by name for a guild."""
        name_clean = name.strip().lower()
        for reason in await self.get_reasons(guild_id):
            if reason.name.lower() == name_clean:
                return reason
        return None

    async def set_reason(
        self,
        guild_id: int,
        name: str,
        points: int,
        description: str | None = None,
    ) -> None:
        """Register or update a preset warning reason with assigned point value."""
        async with self.db.write() as conn:
            await self._materialize_defaults(conn, guild_id, "reasons_customized")
            await conn.execute(
                """
                INSERT INTO warning_reasons (guild_id, name, points, description)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id, name) DO UPDATE SET
                    points = excluded.points,
                    description = excluded.description
                """,
                (guild_id, name.strip().lower(), max(1, points), description),
            )
            self.db.after_commit(lambda: self._cache.delete_sync(f"warn_reasons:{guild_id}"))

    async def delete_reason(self, guild_id: int, name: str) -> bool:
        """Delete a configured warning reason preset."""
        async with self.db.write() as conn:
            await self._materialize_defaults(conn, guild_id, "reasons_customized")
            cursor = await conn.execute(
                "DELETE FROM warning_reasons WHERE guild_id = ? AND LOWER(name) = LOWER(?)",
                (guild_id, name.strip()),
            )
            removed = cursor.rowcount > 0
            self.db.after_commit(lambda: self._cache.delete_sync(f"warn_reasons:{guild_id}"))
        return removed

    async def create_warning(
        self,
        guild_id: int,
        user_id: int,
        moderator_id: int,
        reason: str,
        points: int = 1,
        expires_at: datetime | None = None,
        case_number: int | None = None,
    ) -> WarningRecord:
        """Record a new warning infraction assigned to a user."""
        async with self.db.write() as conn:
            cursor = await conn.execute(
                f"""
                INSERT INTO warnings (
                    guild_id, user_id, moderator_id, reason, points,
                    created_at, expires_at, case_number
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING {_WARNING_COLUMNS}
                """,
                (
                    guild_id,
                    user_id,
                    moderator_id,
                    reason,
                    points,
                    datetime.now(UTC).isoformat(),
                    expires_at.isoformat() if expires_at else None,
                    case_number,
                ),
            )
            row = await cursor.fetchone()
        assert row is not None
        return WarningRecord.model_validate(dict(row))

    async def get_active_points(
        self,
        guild_id: int,
        user_id: int,
        now: datetime | None = None,
    ) -> int:
        """Calculate the total warning points a member holds (not decayed, not pardoned)."""
        ref_time = (now or datetime.now(UTC)).isoformat()
        async with self.db.read() as conn:
            cursor = await conn.execute(
                f"""
                SELECT COALESCE(SUM(points), 0) AS total_points
                FROM warnings
                WHERE guild_id = ? AND user_id = ? AND {_ACTIVE}
                """,
                (guild_id, user_id, ref_time),
            )
            row = await cursor.fetchone()
        return int(row["total_points"]) if row else 0

    async def get_warnings(
        self,
        guild_id: int,
        user_id: int,
        active_only: bool = False,
        now: datetime | None = None,
    ) -> list[WarningRecord]:
        """Fetch warning records for a user ordered by newest first (pardoned ones included)."""
        query = f"SELECT {_WARNING_COLUMNS} FROM warnings WHERE guild_id = ? AND user_id = ?"
        params: list[int | str] = [guild_id, user_id]
        if active_only:
            query += f" AND {_ACTIVE}"
            params.append((now or datetime.now(UTC)).isoformat())
        query += " ORDER BY id DESC"

        async with self.db.read() as conn:
            cursor = await conn.execute(query, tuple(params))
            rows = await cursor.fetchall()
        return [WarningRecord.model_validate(dict(row)) for row in rows]

    async def get_warning(self, guild_id: int, warning_id: int) -> WarningRecord | None:
        """Fetch one warning by its ID within a guild."""
        async with self.db.read() as conn:
            cursor = await conn.execute(
                f"SELECT {_WARNING_COLUMNS} FROM warnings WHERE guild_id = ? AND id = ?",
                (guild_id, warning_id),
            )
            row = await cursor.fetchone()
        return WarningRecord.model_validate(dict(row)) if row else None

    async def pardon_warning(
        self,
        guild_id: int,
        warning_id: int,
        moderator_id: int,
    ) -> WarningRecord | None:
        """Pardon a warning: it stays on record but stops counting towards the member's points.

        Returns the pardoned record, or ``None`` when it does not exist or is already pardoned.
        """
        async with self.db.write() as conn:
            cursor = await conn.execute(
                f"""
                UPDATE warnings
                SET pardoned_at = ?, pardoned_by = ?
                WHERE guild_id = ? AND id = ? AND pardoned_at IS NULL
                RETURNING {_WARNING_COLUMNS}
                """,
                (datetime.now(UTC).isoformat(), moderator_id, guild_id, warning_id),
            )
            row = await cursor.fetchone()
        return WarningRecord.model_validate(dict(row)) if row else None
