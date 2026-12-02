"""Unit tests for ModerationService: actions, escalations, bulk ops, tempbans, and case management."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core.cards import NO_MENTIONS
from core.db import WarningRepository
from core.db.models import CaseAction
from core.exceptions import HierarchyError, UserFacingError
from services.moderation import BULK_BAN_LIMIT, MassBanResult, massban_summary_embed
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


def forbidden() -> discord.Forbidden:
    return discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Permissions")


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


class TestWarningsAtomicityAndPardons:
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
        seen: list[object] = []

        async def ban(*args, **kwargs) -> None:
            seen.append(await bot.tempban_repo.get_tempban(ctx.guild.id, TARGET_ID))

        target.ban.side_effect = ban
        await ctx.bot.moderation.tempban(ctx.guild, ctx.author, target, timedelta(hours=1), "raid")
        await drain_background_tasks()

        assert seen[0] is not None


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
        assert retry_at > now

    async def test_departed_guild_records_are_cleaned_up(self, ctx, bot) -> None:
        service = await self._scheduled(ctx, bot)
        bot.get_guild = lambda guild_id: None
        await service.expire_tempban(ctx.guild.id, 777, "raid", datetime.now(UTC))
        assert await bot.tempban_repo.get_tempban(ctx.guild.id, 777) is None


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


class TestCaseEditing:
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
