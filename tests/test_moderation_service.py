"""Tests for moderation service behavior: escalation, tempban atomicity, bulk bans."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core.exceptions import HierarchyError
from services.moderation import BULK_BAN_LIMIT, MassBanResult, massban_summary_embed
from tests.helpers import (
    BOT_ID,
    GUILD_OWNER_ID,
    MODERATOR_ID,
    FakeGuild,
    drain_background_tasks,
    make_member,
)

TARGET_ID = 500


def forbidden() -> discord.Forbidden:
    return discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Permissions")


@pytest.fixture
def target(guild: FakeGuild):
    return guild.add_member(make_member(TARGET_ID, position=10))


class TestWarnEscalation:
    async def test_below_threshold_does_not_escalate(self, ctx, target) -> None:
        result = await ctx.bot.moderation.warn(
            ctx.guild, ctx.author, target, reason="spam", points=1
        )
        await drain_background_tasks()

        assert result.total_points == 1
        assert result.escalation is None
        assert result.escalation_case is None
        target.timeout.assert_not_awaited()

    async def test_threshold_applies_timeout_and_attributes_it_to_the_bot(
        self, ctx, target, bot
    ) -> None:
        result = await ctx.bot.moderation.warn(
            ctx.guild, ctx.author, target, reason="toxicity", points=3
        )
        await drain_background_tasks()

        assert result.escalation is not None
        assert result.escalation.action == "timeout"
        assert result.escalation_applied is True
        target.timeout.assert_awaited_once()
        assert target.timeout.await_args.args[0] == timedelta(seconds=3600)

        cases = await bot.case_repo.get_cases_for_user(ctx.guild.id, TARGET_ID)
        by_action = {c.action: c for c in cases}
        assert by_action["warn"].moderator_id == MODERATOR_ID
        assert by_action["timeout"].moderator_id == BOT_ID  # never blames the human warner
        assert f"case #{result.case.case_number}" in by_action["timeout"].reason

    async def test_failed_escalation_records_no_phantom_case(self, ctx, target, bot) -> None:
        target.timeout.side_effect = forbidden()

        result = await ctx.bot.moderation.warn(
            ctx.guild, ctx.author, target, reason="toxicity", points=3
        )
        await drain_background_tasks()

        assert result.escalation is not None
        assert result.escalation_applied is False
        assert result.escalation_case is None
        cases = await bot.case_repo.get_cases_for_user(ctx.guild.id, TARGET_ID)
        assert [c.action for c in cases] == ["warn"]

    async def test_only_highest_crossed_threshold_fires(self, ctx, target, bot) -> None:
        # One big warning jumps past both the 3-point timeout and the 5-point kick.
        result = await ctx.bot.moderation.warn(ctx.guild, ctx.author, target, reason="x", points=6)
        await drain_background_tasks()

        assert result.escalation is not None
        assert result.escalation.action == "kick"
        target.kick.assert_awaited_once()
        target.timeout.assert_not_awaited()

    async def test_dm_is_sent_before_a_kick_escalation(self, ctx, target) -> None:
        order: list[str] = []
        target.send.side_effect = lambda *a, **k: order.append("dm")
        target.kick.side_effect = lambda *a, **k: order.append("kick")

        await ctx.bot.moderation.warn(ctx.guild, ctx.author, target, reason="x", points=5)
        await drain_background_tasks()

        assert order == ["dm", "kick"]

    async def test_cannot_warn_someone_who_outranks_you(self, ctx, guild) -> None:
        boss = guild.add_member(make_member(900, position=60))
        with pytest.raises(HierarchyError):
            await ctx.bot.moderation.warn(ctx.guild, ctx.author, boss, reason="x")

    async def test_preset_reason_supplies_points(self, ctx, target) -> None:
        result = await ctx.bot.moderation.warn(ctx.guild, ctx.author, target, reason="hate speech")
        await drain_background_tasks()
        assert result.warning.points == 5
        assert result.escalation is not None
        assert result.escalation.action == "kick"


class TestTempban:
    async def test_schedules_unban_and_bans(self, ctx, target, bot) -> None:
        case, unban_at = await ctx.bot.moderation.tempban(
            ctx.guild, ctx.author, target, timedelta(hours=1), "raid"
        )
        await drain_background_tasks()

        target.ban.assert_awaited_once()
        assert await bot.tempban_repo.get_tempban(ctx.guild.id, TARGET_ID) == unban_at
        assert case.action == "tempban"

    async def test_failed_ban_does_not_leave_a_scheduled_unban(self, ctx, target, bot) -> None:
        target.ban.side_effect = forbidden()

        with pytest.raises(discord.Forbidden):
            await ctx.bot.moderation.tempban(
                ctx.guild, ctx.author, target, timedelta(hours=1), "raid"
            )

        assert await bot.tempban_repo.get_tempban(ctx.guild.id, TARGET_ID) is None
        assert await bot.case_repo.get_cases_for_user(ctx.guild.id, TARGET_ID) == []

    async def test_expiry_is_persisted_before_the_ban_happens(self, ctx, target, bot) -> None:
        """A crash right after banning must not leave a permanent ban without a schedule."""
        seen: list[object] = []

        async def ban(*args, **kwargs) -> None:
            seen.append(await bot.tempban_repo.get_tempban(ctx.guild.id, TARGET_ID))

        target.ban.side_effect = ban
        await ctx.bot.moderation.tempban(ctx.guild, ctx.author, target, timedelta(hours=1), "raid")
        await drain_background_tasks()

        assert seen[0] is not None


def _bulk_ban_outcome(failing: set[int] | None = None) -> AsyncMock:
    failing = failing or set()

    async def bulk_ban(users, **kwargs):
        ids = [u.id for u in users]
        return SimpleNamespace(
            banned=[discord.Object(id=i) for i in ids if i not in failing],
            failed=[discord.Object(id=i) for i in ids if i in failing],
        )

    return AsyncMock(side_effect=bulk_ban)


class TestMassban:
    async def test_uses_bulk_endpoint_and_records_a_case_per_banned_user(self, ctx, bot) -> None:
        ctx.guild.bulk_ban = _bulk_ban_outcome(failing={103})

        result = await ctx.bot.moderation.massban(
            ctx.guild, ctx.author, [101, 102, 103], reason="raid"
        )
        await drain_background_tasks()

        ctx.guild.bulk_ban.assert_awaited_once()
        assert result.banned == [101, 102]
        assert 103 in result.failed
        assert [c.action for c in result.cases] == ["massban", "massban"]
        assert len(await bot.case_repo.get_cases_for_user(ctx.guild.id, 101)) == 1

    async def test_protected_ids_are_skipped_without_calling_discord(self, ctx) -> None:
        ctx.guild.bulk_ban = _bulk_ban_outcome()

        result = await ctx.bot.moderation.massban(
            ctx.guild, ctx.author, [GUILD_OWNER_ID, BOT_ID, MODERATOR_ID]
        )

        assert result.banned == []
        assert sorted(result.failed) == sorted([GUILD_OWNER_ID, BOT_ID, MODERATOR_ID])
        ctx.guild.bulk_ban.assert_not_awaited()

    async def test_members_who_outrank_the_invoker_are_skipped(self, ctx, guild) -> None:
        guild.add_member(make_member(901, position=60))
        ctx.guild.bulk_ban = _bulk_ban_outcome()

        result = await ctx.bot.moderation.massban(ctx.guild, ctx.author, [901, 902])

        assert result.failed == [901]
        assert result.banned == [902]

    async def test_requests_are_chunked_to_the_api_limit(self, ctx) -> None:
        ctx.guild.bulk_ban = _bulk_ban_outcome()
        ids = list(range(10_000, 10_000 + BULK_BAN_LIMIT * 2 + 50))

        result = await ctx.bot.moderation.massban(ctx.guild, ctx.author, ids)
        await drain_background_tasks()

        assert ctx.guild.bulk_ban.await_count == 3
        sizes = [len(call.args[0]) for call in ctx.guild.bulk_ban.await_args_list]
        assert sizes == [BULK_BAN_LIMIT, BULK_BAN_LIMIT, 50]
        assert len(result.banned) == len(ids)

    async def test_failed_request_marks_the_whole_chunk_failed(self, ctx) -> None:
        ctx.guild.bulk_ban = AsyncMock(
            side_effect=discord.HTTPException(MagicMock(status=500), "x")
        )

        result = await ctx.bot.moderation.massban(ctx.guild, ctx.author, [101, 102])

        assert result.banned == []
        assert result.failed == [101, 102]

    async def test_modlog_receives_one_summary_not_one_message_per_user(
        self, ctx, bot, guild
    ) -> None:
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        guild.channels[77] = channel
        await bot.guild_repo.get_or_create(guild.id)
        await bot.guild_repo.set_modlog_channel(guild.id, 77)
        ctx.guild.bulk_ban = _bulk_ban_outcome()

        await ctx.bot.moderation.massban(
            ctx.guild, ctx.author, [101, 102, 103, 104, 105], reason="raid"
        )
        await drain_background_tasks()

        channel.send.assert_awaited_once()
        embed = channel.send.await_args.kwargs["embed"]
        assert "5 user(s)" in embed.title

    def test_summary_embed_lists_case_range_and_truncates_ids(self, moderator) -> None:
        cases = [SimpleNamespace(case_number=n) for n in (4, 5, 6)]
        result = MassBanResult(banned=list(range(30)), failed=[99], cases=cases)  # type: ignore[arg-type]

        embed = massban_summary_embed(moderator, result, "raid")
        fields = {f.name: f.value for f in embed.fields}

        assert fields["Cases"] == "#4 to #6"
        assert fields["Banned / Failed"] == "30 / 1"
        assert "and 10 more" in fields["User IDs"]
