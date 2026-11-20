"""Tests for per-guild data deletion and the departed-guild retention workflow."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cogs.data import Data

GUILD = 111
OTHER = 222


async def _seed(bot, guild_id: int) -> None:
    """Create at least one row in every guild-scoped table."""
    await bot.guild_repo.get_or_create(guild_id)
    await bot.guild_repo.add_role(guild_id, 5, "mod")
    await bot.case_repo.create_case(guild_id, "warn", user_id=9, moderator_id=1, reason="x")
    await bot.tempban_repo.add_tempban(guild_id, 9, datetime.now(UTC) + timedelta(days=1))
    await bot.warning_repo.set_decay(guild_id, 7)
    await bot.warning_repo.set_reason(guild_id, "custom", points=2)
    await bot.warning_repo.set_action(guild_id, 4, "kick")
    await bot.warning_repo.create_warning(guild_id, 9, 1, "x", points=1, expires_at=None)
    await bot.reminder_repo.create_reminder(
        user_id=1,
        guild_id=guild_id,
        channel_id=2,
        message="hi",
        remind_at=datetime.now(UTC) + timedelta(hours=1),
    )


async def _row_counts(db, guild_id: int) -> dict[str, int]:
    tables = (
        "guild_settings",
        "guild_modules",
        "guild_roles",
        "mod_cases",
        "temp_bans",
        "warning_settings",
        "warning_reasons",
        "warning_actions",
        "warnings",
        "reminders",
    )
    counts: dict[str, int] = {}
    async with db.read() as conn:
        for table in tables:
            row = await (
                await conn.execute(f"SELECT COUNT(*) FROM {table} WHERE guild_id = ?", (guild_id,))
            ).fetchone()
            counts[table] = row[0]
    return counts


class TestDeleteGuildData:
    async def test_removes_every_table_for_that_guild_only(self, bot, db) -> None:
        await _seed(bot, GUILD)
        await _seed(bot, OTHER)
        assert all(n > 0 for n in (await _row_counts(db, GUILD)).values())

        await bot.guild_repo.delete_guild_data(GUILD)

        assert all(n == 0 for n in (await _row_counts(db, GUILD)).values())
        assert all(n > 0 for n in (await _row_counts(db, OTHER)).values())

    async def test_caches_do_not_serve_deleted_settings(self, bot) -> None:
        await bot.guild_repo.get_or_create(GUILD, default_prefix="?")
        await bot.guild_repo.add_role(GUILD, 5, "mod")
        assert await bot.guild_repo.get_prefix(GUILD) == "?"

        await bot.guild_repo.delete_guild_data(GUILD)

        assert await bot.guild_repo.get(GUILD) is None
        assert await bot.guild_repo.get_roles(GUILD, "mod") == set()

    async def test_guild_is_reprovisioned_cleanly_afterwards(self, bot) -> None:
        await _seed(bot, GUILD)
        await bot.guild_repo.delete_guild_data(GUILD)
        settings = await bot.guild_repo.get_or_create(GUILD, default_prefix="!")
        assert settings.prefix == "!"
        assert all((await bot.guild_repo.get_module_states(GUILD)).values())


class TestDepartureTracking:
    async def test_mark_left_keeps_the_first_departure_time(self, bot) -> None:
        await bot.guild_repo.get_or_create(GUILD)
        first = datetime(2026, 1, 1, tzinfo=UTC)
        await bot.guild_repo.mark_left(GUILD, when=first)
        await bot.guild_repo.mark_left(GUILD, when=first + timedelta(days=5))
        settings = await bot.guild_repo.get(GUILD)
        assert settings is not None
        assert settings.left_at == first

    async def test_rejoining_clears_the_marker(self, bot) -> None:
        await bot.guild_repo.get_or_create(GUILD)
        await bot.guild_repo.mark_left(GUILD)
        await bot.guild_repo.mark_rejoined(GUILD)
        settings = await bot.guild_repo.get(GUILD)
        assert settings is not None
        assert settings.left_at is None

    async def test_only_guilds_past_the_cutoff_are_due(self, bot) -> None:
        now = datetime.now(UTC)
        for guild_id, days_ago in ((1, 40), (2, 10), (3, None)):
            await bot.guild_repo.get_or_create(guild_id)
            if days_ago is not None:
                await bot.guild_repo.mark_left(guild_id, when=now - timedelta(days=days_ago))

        due = await bot.guild_repo.get_guilds_left_before(now - timedelta(days=30))
        assert due == [1]


class TestRetentionWorker:
    @staticmethod
    def _cog(bot, present: set[int]) -> Data:
        bot.get_guild = lambda guild_id: object() if guild_id in present else None
        bot.purge_guild_data = AsyncMock()
        bot.config.data_retention_days = 30
        return Data(bot)  # type: ignore[arg-type]

    async def test_reconcile_marks_guilds_missing_from_the_gateway(self, bot) -> None:
        for guild_id in (1, 2):
            await bot.guild_repo.get_or_create(guild_id)
        cog = self._cog(bot, present={1})

        await cog.reconcile_departures()

        assert (await bot.guild_repo.get(1)).left_at is None
        assert (await bot.guild_repo.get(2)).left_at is not None

    async def test_expired_departures_are_purged_and_recent_ones_kept(self, bot) -> None:
        now = datetime.now(UTC)
        for guild_id, days_ago in ((1, 40), (2, 5)):
            await bot.guild_repo.get_or_create(guild_id)
            await bot.guild_repo.mark_left(guild_id, when=now - timedelta(days=days_ago))
        cog = self._cog(bot, present=set())

        await cog.retention_worker.coro(cog)

        bot.purge_guild_data.assert_awaited_once_with(1)

    async def test_a_guild_the_bot_is_back_in_is_never_purged(self, bot) -> None:
        await bot.guild_repo.get_or_create(1)
        await bot.guild_repo.mark_left(1, when=datetime.now(UTC) - timedelta(days=90))
        cog = self._cog(bot, present={1})

        await cog.retention_worker.coro(cog)

        bot.purge_guild_data.assert_not_awaited()
        assert (await bot.guild_repo.get(1)).left_at is None

    async def test_worker_errors_are_reported_not_raised(self, bot) -> None:
        cog = self._cog(bot, present=set())
        bot.guild_repo = SimpleNamespace(
            get_all_guild_ids=AsyncMock(side_effect=RuntimeError("db"))
        )
        await cog.retention_worker.coro(cog)


@pytest.mark.parametrize("days", [0, -1])
def test_retention_days_must_be_positive(days: int) -> None:
    from pydantic import ValidationError

    from core.config import BotConfig

    with pytest.raises(ValidationError):
        BotConfig(data_retention_days=days)
