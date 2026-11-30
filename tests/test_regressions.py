"""Regression tests for concurrency, atomicity, pardons, converters, views and persistence."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands

from cogs.reminders import MAX_REMINDERS_PER_USER, Reminders, next_occurrence
from core.converters import (
    DurationConverter,
    SlowmodeConverter,
    SnowflakeConverter,
    SnowflakeListConverter,
    TimeoutDurationConverter,
)
from core.db import DatabaseManager, StatusRepository, WarningRepository
from core.db.models import CaseAction, ReminderRecord
from core.errors import expected_error_embed
from core.exceptions import UserFacingError
from tests.helpers import MODERATOR_ID, FakeGuild, drain_background_tasks, make_member
from tests.test_views import make_interaction
from views.base import BaseView

TARGET_ID = 500


@pytest.fixture
def target(guild: FakeGuild):
    return guild.add_member(make_member(TARGET_ID, position=10))


class TestWarningsAreAtomic:
    async def test_concurrent_warnings_trigger_an_escalation_exactly_once(
        self, ctx, target, bot
    ) -> None:
        """Two moderators warning at once must not both (or neither) cross the 3-point threshold."""
        results = await asyncio.gather(
            *(
                bot.moderation.warn(ctx.guild, ctx.author, target, "spam", points=2)
                for _ in range(2)
            )
        )
        await drain_background_tasks()

        assert sorted(r.total_points for r in results) == [2, 4]
        assert sum(r.escalation is not None for r in results) == 1
        target.timeout.assert_awaited_once()
        assert await bot.warning_repo.get_active_points(ctx.guild.id, TARGET_ID) == 4

    async def test_failed_warning_leaves_no_case_behind(
        self, ctx, target, bot, monkeypatch
    ) -> None:
        monkeypatch.setattr(
            WarningRepository, "create_warning", AsyncMock(side_effect=RuntimeError("disk full"))
        )

        with pytest.raises(RuntimeError):
            await bot.moderation.warn(ctx.guild, ctx.author, target, "spam")

        assert await bot.case_repo.get_cases_for_user(ctx.guild.id, TARGET_ID) == []
        assert await bot.warning_repo.get_warnings(ctx.guild.id, TARGET_ID) == []


class TestPardons:
    async def test_pardon_removes_points_keeps_the_record_and_logs_a_case(
        self, ctx, target, bot
    ) -> None:
        result = await bot.moderation.warn(ctx.guild, ctx.author, target, "spam", points=2)

        warning, case = await bot.moderation.pardon_warning(
            ctx.guild, ctx.author, result.warning.id
        )
        await drain_background_tasks()

        assert warning.is_pardoned
        assert case.action is CaseAction.PARDON
        assert (case.user_id, case.moderator_id) == (TARGET_ID, MODERATOR_ID)
        assert await bot.warning_repo.get_active_points(ctx.guild.id, TARGET_ID) == 0
        assert len(await bot.warning_repo.get_warnings(ctx.guild.id, TARGET_ID)) == 1

    async def test_pardon_twice_or_unknown_id_is_a_user_facing_error(
        self, ctx, target, bot
    ) -> None:
        result = await bot.moderation.warn(ctx.guild, ctx.author, target, "spam")
        await bot.moderation.pardon_warning(ctx.guild, ctx.author, result.warning.id)

        for warning_id in (result.warning.id, 9999):
            with pytest.raises(UserFacingError, match="not found"):
                await bot.moderation.pardon_warning(ctx.guild, ctx.author, warning_id)

    async def test_pardoned_points_do_not_count_towards_escalation(self, ctx, target, bot) -> None:
        first = await bot.moderation.warn(ctx.guild, ctx.author, target, "x", points=2)
        await bot.moderation.pardon_warning(ctx.guild, ctx.author, first.warning.id)

        second = await bot.moderation.warn(ctx.guild, ctx.author, target, "x", points=2)

        assert second.total_points == 2
        assert second.escalation is None


class TestTransactions:
    async def test_outermost_write_commits_and_failure_rolls_back(
        self, db: DatabaseManager
    ) -> None:
        async with db.write() as conn:
            await conn.execute("INSERT INTO bot_statuses (text) VALUES ('kept')")

        with pytest.raises(RuntimeError):
            async with db.write() as conn:
                await conn.execute("INSERT INTO bot_statuses (text) VALUES ('lost')")
                raise RuntimeError("boom")

        async with db.read() as conn:
            rows = await (await conn.execute("SELECT text FROM bot_statuses")).fetchall()
        assert [row["text"] for row in rows] == ["kept"]

    async def test_nested_write_joins_the_outer_transaction(self, db: DatabaseManager) -> None:
        with pytest.raises(RuntimeError):
            async with db.write():
                async with db.write() as inner:
                    await inner.execute("INSERT INTO bot_statuses (text) VALUES ('nested')")
                raise RuntimeError("outer fails after inner succeeded")

        async with db.read() as conn:
            assert await (await conn.execute("SELECT 1 FROM bot_statuses")).fetchone() is None


class TestStatusRepository:
    async def test_seed_only_fills_an_empty_table_and_changes_persist(self, db) -> None:
        repo = StatusRepository(db)
        await repo.seed(["one", "two"])
        await repo.seed(["ignored"])
        assert await repo.get_all() == ["one", "two"]

        assert await repo.add("three") is True
        assert await repo.add("three") is False
        assert await repo.remove("one") is True
        assert await repo.remove("one") is False
        assert await repo.get_all() == ["two", "three"]


class TestConverters:
    @pytest.fixture
    def ctx(self):
        return MagicMock(spec=commands.Context)

    async def test_duration_bounds_and_errors(self, ctx) -> None:
        assert await DurationConverter().convert(ctx, "1h30m") == timedelta(hours=1, minutes=30)
        assert await TimeoutDurationConverter().convert(ctx, "28d") == timedelta(days=28)
        with pytest.raises(commands.BadArgument, match="Could not read"):
            await DurationConverter().convert(ctx, "soon")
        with pytest.raises(commands.BadArgument, match="cannot exceed 28 days"):
            await TimeoutDurationConverter().convert(ctx, "29d")

    async def test_slowmode_accepts_seconds_or_durations_within_range(self, ctx) -> None:
        converter = SlowmodeConverter()
        assert await converter.convert(ctx, "30") == 30
        assert await converter.convert(ctx, "5m") == 300
        assert await converter.convert(ctx, "0") == 0
        for bad in ("abc", "21601", "7h"):
            with pytest.raises(commands.BadArgument):
                await converter.convert(ctx, bad)

    async def test_snowflakes(self, ctx) -> None:
        assert await SnowflakeConverter().convert(ctx, " 123456789012345678 ") == 123456789012345678
        assert await SnowflakeConverter().convert(ctx, "<@123>") == 123
        with pytest.raises(commands.BadArgument):
            await SnowflakeConverter().convert(ctx, "abc")

        assert await SnowflakeListConverter().convert(ctx, "1, 2 2 x 3") == [1, 2, 3]
        with pytest.raises(commands.BadArgument, match="No valid"):
            await SnowflakeListConverter().convert(ctx, "x y")


class TestUserFacingError:
    def test_renders_as_an_error_embed_with_its_title(self) -> None:
        embed = expected_error_embed(UserFacingError("Nope.", title="Denied"))
        assert embed is not None
        assert (embed.title, embed.description) == ("Denied", "Nope.")


class TestBaseView:
    async def test_only_the_invoker_may_interact(self, guild, bot) -> None:
        view = BaseView(invoker_id=MODERATOR_ID)
        stranger = make_interaction(make_member(999), guild, bot=bot)

        assert await view.interaction_check(stranger) is False
        stranger.response.send_message.assert_awaited_once()
        assert await view.interaction_check(make_interaction(make_member(MODERATOR_ID))) is True

    async def test_callback_errors_reach_the_user_with_a_reference(self, guild, bot) -> None:
        view = BaseView(invoker_id=MODERATOR_ID)
        interaction = make_interaction(make_member(MODERATOR_ID), guild, bot=bot)
        interaction.response.is_done = MagicMock(return_value=False)

        await view.on_error(interaction, RuntimeError("kaboom"), MagicMock())

        embed = interaction.response.send_message.await_args.kwargs["embed"]
        assert embed.title == "Something went wrong"
        assert "Reference:" in embed.footer.text

    async def test_user_facing_errors_in_callbacks_are_shown_as_is(self, guild, bot) -> None:
        view = BaseView()
        interaction = make_interaction(make_member(MODERATOR_ID), guild, bot=bot)
        interaction.response.is_done = MagicMock(return_value=False)

        await view.on_error(interaction, UserFacingError("Try again later."), MagicMock())

        embed = interaction.response.send_message.await_args.kwargs["embed"]
        assert embed.description == "Try again later."

    async def test_timeout_disables_controls_and_edits_the_message(self) -> None:
        class Buttons(BaseView):
            @discord.ui.button(label="x")
            async def button(self, interaction, button) -> None: ...

        view = Buttons()
        view.message = MagicMock(edit=AsyncMock())

        await view.on_timeout()

        assert all(child.disabled for child in view.children)
        view.message.edit.assert_awaited_once_with(view=view)


def _recurring(remind_at: datetime, seconds: int = 3600) -> ReminderRecord:
    return ReminderRecord(
        id=1, user_id=1, message="x", remind_at=remind_at, repeat_interval_seconds=seconds
    )


class TestReminders:
    def test_recurring_schedule_does_not_drift_with_delivery_delay(self) -> None:
        scheduled = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        late = scheduled + timedelta(seconds=14)  # the worker polls every 15 seconds

        assert next_occurrence(_recurring(scheduled), late) == scheduled + timedelta(hours=1)

    def test_runs_missed_while_offline_are_skipped(self) -> None:
        scheduled = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        back_online = scheduled + timedelta(hours=5, minutes=20)

        assert next_occurrence(_recurring(scheduled), back_online) == scheduled + timedelta(hours=6)

    async def test_users_cannot_hold_unlimited_reminders(self, bot, ctx) -> None:
        for _ in range(MAX_REMINDERS_PER_USER):
            await bot.reminder_repo.create_reminder(
                ctx.author.id, None, None, "x", datetime.now(UTC) + timedelta(hours=1)
            )

        with pytest.raises(UserFacingError, match="at most"):
            await Reminders(bot)._ensure_capacity(ctx.author.id)  # type: ignore[arg-type]
        await Reminders(bot)._ensure_capacity(ctx.author.id + 1)  # type: ignore[arg-type]
