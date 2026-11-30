"""Tests for the individual moderation actions and case editing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core.cards import NO_MENTIONS
from core.exceptions import HierarchyError, UserFacingError
from tests.helpers import (
    BOT_ID,
    GUILD_OWNER_ID,
    MODERATOR_ID,
    FakeGuild,
    drain_background_tasks,
    make_member,
    view_text,
)

TARGET_ID = 500


@pytest.fixture
def target(guild: FakeGuild):
    return guild.add_member(make_member(TARGET_ID, position=10))


async def _only_case(bot, guild_id: int, user_id: int):
    cases = await bot.case_repo.get_cases_for_user(guild_id, user_id)
    assert len(cases) == 1
    return cases[0]


class TestDirectActions:
    async def test_kick_dms_kicks_and_records_the_case(self, ctx, target, bot) -> None:
        case = await ctx.bot.moderation.kick(ctx.guild, ctx.author, target, "spam")
        await drain_background_tasks()

        target.send.assert_awaited_once()
        target.kick.assert_awaited_once()
        assert "spam" in target.kick.await_args.kwargs["reason"]
        assert str(MODERATOR_ID) in target.kick.await_args.kwargs["reason"]
        stored = await _only_case(bot, ctx.guild.id, TARGET_ID)
        assert (stored.action, stored.moderator_id, stored.case_number) == ("kick", MODERATOR_ID, 1)
        assert case.case_number == stored.case_number

    async def test_closed_dms_do_not_block_the_action(self, ctx, target) -> None:
        target.send.side_effect = discord.Forbidden(MagicMock(status=403), "cannot dm")
        await ctx.bot.moderation.ban(ctx.guild, ctx.author, target, "raid")
        await drain_background_tasks()
        target.ban.assert_awaited_once()

    async def test_failed_action_records_no_case(self, ctx, target, bot) -> None:
        target.ban.side_effect = discord.Forbidden(MagicMock(status=403), "no")
        with pytest.raises(discord.Forbidden):
            await ctx.bot.moderation.ban(ctx.guild, ctx.author, target, "raid")
        assert await bot.case_repo.get_cases_for_user(ctx.guild.id, TARGET_ID) == []

    async def test_outranked_target_is_rejected_before_anything_happens(self, ctx, guild) -> None:
        boss = guild.add_member(make_member(900, position=70))
        for action in (ctx.bot.moderation.kick, ctx.bot.moderation.ban):
            with pytest.raises(HierarchyError):
                await action(ctx.guild, ctx.author, boss, "x")
        boss.kick.assert_not_awaited()
        boss.ban.assert_not_awaited()
        boss.send.assert_not_awaited()

    async def test_softban_bans_then_unbans_and_clamps_days(self, ctx, target) -> None:
        _, unbanned = await ctx.bot.moderation.softban(
            ctx.guild, ctx.author, target, days=99, reason="clean up"
        )
        assert unbanned
        await drain_background_tasks()

        ctx.guild.ban.assert_awaited_once()
        assert ctx.guild.ban.await_args.kwargs["delete_message_seconds"] == 7 * 86400
        ctx.guild.unban.assert_awaited_once()

    async def test_timeout_and_untimeout(self, ctx, target, bot) -> None:
        await ctx.bot.moderation.timeout(
            ctx.guild, ctx.author, target, timedelta(minutes=30), "cool off"
        )
        assert target.timeout.await_args.args[0] == timedelta(minutes=30)

        await ctx.bot.moderation.untimeout(ctx.guild, ctx.author, target, "forgiven")
        assert target.timeout.await_args.args[0] is None
        await drain_background_tasks()

        actions = [
            c.action for c in await bot.case_repo.get_cases_for_user(ctx.guild.id, TARGET_ID)
        ]
        assert sorted(actions) == ["timeout", "untimeout"]


class TestHackbanAndUnban:
    async def test_hackban_by_id_bans_a_user_who_is_not_in_the_server(self, ctx, bot) -> None:
        user, case = await ctx.bot.moderation.hackban(ctx.guild, ctx.author, 777, "known raider")
        await drain_background_tasks()

        assert user is None
        banned = ctx.guild.ban.await_args.args[0]
        assert banned.id == 777
        assert case.action == "hackban"

    async def test_hackban_of_a_present_member_goes_through_normal_ban(self, ctx, target) -> None:
        member, case = await ctx.bot.moderation.hackban(ctx.guild, ctx.author, TARGET_ID, "x")
        await drain_background_tasks()
        assert member is target
        target.ban.assert_awaited_once()
        assert case.action == "ban"

    @pytest.mark.parametrize("protected", [GUILD_OWNER_ID, BOT_ID, MODERATOR_ID])
    async def test_hackban_refuses_owner_bot_and_self(self, ctx, protected) -> None:
        with pytest.raises(HierarchyError):
            await ctx.bot.moderation.hackban(ctx.guild, ctx.author, protected, "x")
        ctx.guild.ban.assert_not_awaited()

    async def test_unban_clears_a_scheduled_tempban(self, ctx, bot) -> None:
        await bot.tempban_repo.add_tempban(ctx.guild.id, 777, datetime.now(UTC) + timedelta(days=1))

        user, reinvited, case = await ctx.bot.moderation.unban(
            ctx.guild, ctx.author, 777, reason="appeal accepted"
        )
        await drain_background_tasks()

        ctx.guild.unban.assert_awaited_once()
        assert reinvited is False
        assert user is None
        assert case.action == "unban"
        assert await bot.tempban_repo.get_tempban(ctx.guild.id, 777) is None


class TestSoftbanFailure:
    async def test_failed_unban_is_reported_and_recorded(self, ctx, target, bot) -> None:
        ctx.guild.unban.side_effect = discord.Forbidden(MagicMock(status=403), "no")

        case, unbanned = await ctx.bot.moderation.softban(
            ctx.guild, ctx.author, target, reason="clean up"
        )
        await drain_background_tasks()

        assert unbanned is False
        assert case.action == "softban"
        assert "unban failed" in case.reason
        assert len(await bot.case_repo.get_cases_for_user(ctx.guild.id, TARGET_ID)) == 1


class TestEditCaseReason:
    async def test_unknown_case(self, ctx) -> None:
        with pytest.raises(UserFacingError, match="#99"):
            await ctx.bot.modlog.edit_case_reason(ctx.guild, 99, "new")

    async def test_updates_database_and_the_modlog_message(self, ctx, bot, guild, target) -> None:
        await ctx.bot.moderation.kick(ctx.guild, ctx.author, target, "old reason")
        await drain_background_tasks()

        channel = MagicMock(spec=discord.TextChannel)
        logged = MagicMock()
        logged.edit = AsyncMock()
        channel.fetch_message = AsyncMock(return_value=logged)
        channel.send = AsyncMock(return_value=MagicMock(id=4242))
        guild.channels[77] = channel
        await bot.guild_repo.get_or_create(guild.id)
        await bot.guild_repo.set_modlog_channel(guild.id, 77)
        await bot.case_repo.update_message_id(guild.id, 1, 4242)

        updated = await ctx.bot.modlog.edit_case_reason(ctx.guild, 1, "corrected reason")

        assert updated.reason == "corrected reason"
        assert (await bot.case_repo.get_case(guild.id, 1)).reason == "corrected reason"  # type: ignore[union-attr]
        channel.fetch_message.assert_awaited_once_with(4242)
        kwargs = logged.edit.await_args.kwargs
        assert kwargs["allowed_mentions"] is NO_MENTIONS
        assert "corrected reason" in view_text(kwargs["view"])

    async def test_missing_modlog_message_does_not_fail_the_edit(
        self, ctx, bot, guild, target
    ) -> None:
        await ctx.bot.moderation.kick(ctx.guild, ctx.author, target, "old")
        await drain_background_tasks()
        channel = MagicMock(spec=discord.TextChannel)
        channel.fetch_message = AsyncMock(
            side_effect=discord.NotFound(MagicMock(status=404), "gone")
        )
        guild.channels[77] = channel
        await bot.guild_repo.get_or_create(guild.id)
        await bot.guild_repo.set_modlog_channel(guild.id, 77)
        await bot.case_repo.update_message_id(guild.id, 1, 1)

        await ctx.bot.modlog.edit_case_reason(ctx.guild, 1, "still saved")
        assert (await bot.case_repo.get_case(guild.id, 1)).reason == "still saved"  # type: ignore[union-attr]


class TestTempbanExpiry:
    """The background unban worker must never silently turn a tempban into a permanent ban."""

    @staticmethod
    async def _scheduled(ctx, bot):
        await bot.tempban_repo.add_tempban(
            ctx.guild.id, 777, datetime.now(UTC) - timedelta(minutes=1)
        )
        bot.get_guild = lambda guild_id: ctx.guild if guild_id == ctx.guild.id else None
        return bot.moderation

    async def test_expired_ban_is_lifted_forgotten_and_logged_as_a_case(self, ctx, bot) -> None:
        service = await self._scheduled(ctx, bot)

        case = await service.expire_tempban(ctx.guild.id, 777, "raid", datetime.now(UTC))
        await drain_background_tasks()

        ctx.guild.unban.assert_awaited_once()
        assert await bot.tempban_repo.get_tempban(ctx.guild.id, 777) is None
        assert case is not None
        assert (case.action, case.user_id, case.moderator_id) == ("unban", 777, BOT_ID)
        assert "Tempban expired" in case.reason

    async def test_already_unbanned_users_are_just_forgotten(self, ctx, bot) -> None:
        service = await self._scheduled(ctx, bot)
        ctx.guild.unban.side_effect = discord.NotFound(MagicMock(status=404), "unknown ban")
        assert await service.expire_tempban(ctx.guild.id, 777, "raid", datetime.now(UTC)) is None
        assert await bot.tempban_repo.get_tempban(ctx.guild.id, 777) is None

    async def test_refused_unban_is_kept_and_retried_later(self, ctx, bot) -> None:
        service = await self._scheduled(ctx, bot)
        ctx.guild.unban.side_effect = discord.Forbidden(MagicMock(status=403), "missing perms")
        now = datetime.now(UTC)

        await service.expire_tempban(ctx.guild.id, 777, "raid", now)

        retry_at = await bot.tempban_repo.get_tempban(ctx.guild.id, 777)
        assert retry_at is not None
        assert retry_at > now  # rescheduled, not dropped and not spinning every 30 seconds

    async def test_departed_guild_records_are_cleaned_up(self, ctx, bot) -> None:
        service = await self._scheduled(ctx, bot)
        bot.get_guild = lambda guild_id: None
        await service.expire_tempban(ctx.guild.id, 777, "raid", datetime.now(UTC))
        assert await bot.tempban_repo.get_tempban(ctx.guild.id, 777) is None
