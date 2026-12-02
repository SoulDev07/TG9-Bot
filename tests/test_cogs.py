"""Unit tests for extension cogs: loading, commands, aliases, and command callbacks."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from cogs.builder import Builder
from cogs.cases import Cases
from cogs.cleanup import Cleanup
from cogs.fun import Fun
from cogs.general import General
from cogs.help import Help
from cogs.moderation import Moderation
from cogs.owner import Owner
from cogs.reminders import MAX_REMINDERS_PER_USER, Reminders, next_occurrence
from cogs.selfroles import SelfRoles
from cogs.setup import Setup
from cogs.staffroles import StaffRoles
from cogs.utility import Utility
from cogs.warnings import Warnings
from core.db.models import ReminderRecord
from core.exceptions import UserFacingError
from tests.helpers import FakeGuild, make_member


def sent_embeds(ctx) -> list[discord.Embed]:
    return [c.kwargs["embed"] for c in ctx.send.await_args_list if "embed" in c.kwargs]


def _recurring(remind_at: datetime, seconds: int = 3600) -> ReminderRecord:
    return ReminderRecord(
        id=1, user_id=1, message="x", remind_at=remind_at, repeat_interval_seconds=seconds
    )


@pytest.fixture
def target_member(guild: FakeGuild):
    return guild.add_member(make_member(500, position=10))


@pytest.mark.asyncio
async def test_cog_instantiation() -> None:
    """Verify all cogs instantiate without error given a mock bot instance."""
    mock_bot = MagicMock()
    mock_bot.config.prefix = "!"
    mock_bot.config.statuses = []
    mock_bot.config.is_owner.return_value = True

    cogs = [
        Builder(mock_bot),
        Cases(mock_bot),
        Cleanup(mock_bot),
        Fun(mock_bot),
        General(mock_bot),
        Help(mock_bot),
        Moderation(mock_bot),
        Owner(mock_bot),
        Reminders(mock_bot),
        SelfRoles(mock_bot),
        Setup(mock_bot),
        StaffRoles(mock_bot),
        Utility(mock_bot),
        Warnings(mock_bot),
    ]

    for cog in cogs:
        assert cog is not None
        assert len(cog.get_commands()) > 0
        if hasattr(cog, "cog_unload"):
            unload_res = cog.cog_unload()
            if inspect.isawaitable(unload_res):
                await unload_res

    mod_cog = Moderation(mock_bot)
    mod_cmd_names = {c.name for c in mod_cog.get_commands()}
    assert "timeout" in mod_cmd_names
    assert "massban" in mod_cmd_names
    assert "untimeout" in mod_cmd_names
    if hasattr(mod_cog, "cog_unload"):
        unload_res = mod_cog.cog_unload()
        if inspect.isawaitable(unload_res):
            await unload_res

    gen_cog = General(mock_bot)
    gen_cmd_names = {c.name for c in gen_cog.get_commands()}
    assert "userinfo" in gen_cmd_names
    assert "serverinfo" in gen_cmd_names
    assert "avatar" in gen_cmd_names

    fun_cog = Fun(mock_bot)
    fun_cmd_names = {c.name for c in fun_cog.get_commands()}
    assert "roll" in fun_cmd_names
    assert "8ball" in fun_cmd_names

    owner_cog = Owner(mock_bot)
    owner_cmd_names = {c.name for c in owner_cog.get_commands()}
    assert "sync" in owner_cmd_names
    assert "cogs" in owner_cmd_names
    assert "shutdown" in owner_cmd_names
    assert "eval" not in owner_cmd_names

    owner_map = {c.name: c for c in owner_cog.get_commands()}
    assert "extensions" in owner_map["cogs"].aliases
    assert "sd" in owner_map["shutdown"].aliases

    setup_cog = Setup(mock_bot)
    setup_map = {c.name: c for c in setup_cog.get_commands()}
    assert "config" in setup_map["settings"].aliases

    utility_map = {c.name: c for c in Utility(mock_bot).get_commands()}
    assert {"say", "embed", "slowmode", "announce"} <= set(utility_map)
    assert "echo" in utility_map["say"].aliases
    assert "sm" in utility_map["slowmode"].aliases
    assert "broadcast" in utility_map["announce"].aliases

    staff_map = {c.name: c for c in StaffRoles(mock_bot).get_commands()}
    assert "role" in staff_map["roles"].aliases

    selfrole_names = {c.name for c in SelfRoles(mock_bot).get_commands()}
    assert {"selfroles", "selfrole"} <= selfrole_names

    gen_map = {c.name: c for c in gen_cog.get_commands()}
    assert "botinfo" in gen_map["info"].aliases
    assert "latency" in gen_map["ping"].aliases
    assert "support" in gen_map["server"].aliases

    builder_cog = Builder(mock_bot)
    builder_cmd_names = {c.name for c in builder_cog.get_commands()}
    assert "builder" in builder_cmd_names
    assert "edit" in builder_cmd_names
    builder_map = {c.name: c for c in builder_cog.get_commands()}
    assert "embedbuilder" in builder_map["builder"].aliases

    reminders_cog = Reminders(mock_bot)
    reminders_cmd_names = {c.name for c in reminders_cog.get_commands()}
    assert "remindme" in reminders_cmd_names
    assert "reminders" in reminders_cmd_names
    assert "remindrepeat" in reminders_cmd_names
    reminders_map = {c.name: c for c in reminders_cog.get_commands()}
    assert "timer" in reminders_map["remindme"].aliases
    assert "remind" in reminders_map["remindme"].aliases
    assert "remindlist" in reminders_map["reminders"].aliases
    assert "recurring" in reminders_map["remindrepeat"].aliases
    if hasattr(reminders_cog, "cog_unload"):
        unload_res = reminders_cog.cog_unload()
        if inspect.isawaitable(unload_res):
            await unload_res


class TestCleanup:
    @pytest.fixture
    def cog(self, bot, ctx):
        ctx.channel.purge = AsyncMock(return_value=[MagicMock(), MagicMock()])
        return Cleanup(bot)

    async def test_purge_reports_count(self, cog, ctx):
        await cog.purge.callback(cog, ctx, amount=10)
        ctx.channel.purge.assert_awaited_once()
        assert ctx.channel.purge.await_args.kwargs["limit"] == 10
        assert "2" in sent_embeds(ctx)[-1].description

    @pytest.mark.parametrize(
        "method,kwargs",
        [
            ("purge_user", {"amount": 5}),
            ("purge_bot", {"amount": 5}),
            ("purge_contains", {"text": "bad", "amount": 5}),
            ("purge_embeds", {"amount": 5}),
            ("purge_files", {"amount": 5}),
        ],
    )
    async def test_filtered_purges_pass_a_check(self, cog, ctx, target_member, method, kwargs):
        if method == "purge_user":
            kwargs = {**kwargs, "member": target_member}
        await getattr(cog, method).callback(cog, ctx, **kwargs)
        assert callable(ctx.channel.purge.await_args.kwargs["check"])

    async def test_purge_after_uses_the_message_id(self, cog, ctx):
        await cog.purge_after.callback(cog, ctx, message_id=12345, limit=5)
        assert ctx.channel.purge.await_args.kwargs["after"].id == 12345


class TestGeneral:
    @pytest.fixture
    def cog(self, bot, ctx, guild, target_member):
        bot.guilds = [guild]
        bot.start_time = datetime.now(UTC)
        bot.latency = 0.05
        bot.user.name = "Tg9"
        bot.user.display_avatar = MagicMock(url="http://avatar")
        now = datetime.now(UTC)
        target_member.created_at = now
        target_member.joined_at = now
        target_member.display_avatar = MagicMock(url="http://avatar")
        guild.created_at = now
        guild.owner = target_member
        guild.text_channels = []
        guild.voice_channels = []
        guild.roles = []
        return General(bot)

    async def test_prefix_view_update_and_limits(self, cog, ctx, bot):
        await cog.prefix.callback(cog, ctx, new_prefix=None)
        await cog.prefix.callback(cog, ctx, new_prefix="?")
        assert await bot.guild_repo.get_prefix(ctx.guild.id, default="!") == "?"
        with pytest.raises(UserFacingError, match="between 1 and 10"):
            await cog.prefix.callback(cog, ctx, new_prefix="toolongprefix123")
        assert await bot.guild_repo.get_prefix(ctx.guild.id, default="!") == "?"

    async def test_userinfo_and_avatar(self, cog, ctx, target_member):
        await cog.userinfo.callback(cog, ctx, member=target_member)
        await cog.avatar.callback(cog, ctx, user=target_member)
        assert len(sent_embeds(ctx)) == 2

    async def test_poll_and_serverinfo(self, cog, ctx):
        await cog.poll.callback(cog, ctx, question="Favorite fruit?", answers="Apple|Pear")
        poll = ctx.send.await_args.kwargs["poll"]
        assert poll.question == "Favorite fruit?"
        assert [a.text for a in poll.answers] == ["Apple", "Pear"]
        await cog.serverinfo.callback(cog, ctx)
        assert ctx.send.await_count == 2


class TestReminders:
    async def test_delivery_reschedules_recurring_reminders(self, bot, ctx):
        cog = Reminders(bot)
        record = await bot.reminder_repo.create_reminder(
            user_id=ctx.author.id,
            guild_id=ctx.guild.id,
            channel_id=ctx.channel.id,
            message="Time to wake up",
            remind_at=datetime.now(UTC),
            repeat_interval_seconds=3600,
        )
        channel = AsyncMock(spec=discord.TextChannel)
        ctx.guild.channels[ctx.channel.id] = channel
        bot.get_guild = MagicMock(return_value=ctx.guild)
        now = datetime.now(UTC)
        await cog._deliver_reminder(record, now)
        channel.send.assert_awaited()
        updated = await bot.reminder_repo.get_reminder(record.id)
        assert updated is not None and updated.remind_at > now

    def test_recurring_schedule_does_not_drift_with_delivery_delay(self) -> None:
        scheduled = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        late = scheduled + timedelta(seconds=14)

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


class TestModerationExtras:
    @pytest.fixture
    def cog(self, bot, ctx, monkeypatch):
        async def confirm(self, timeout=None):
            self.value = True

        monkeypatch.setattr("views.confirm.ConfirmView.wait", confirm)
        return Moderation(bot)

    async def test_hackban_records_case(self, cog, ctx, bot):
        await cog.hackban.callback(cog, ctx, user_id=12345, reason="Prebanned")
        assert sent_embeds(ctx)[-1].title == "User Pre-emptively Banned"
        assert await bot.case_repo.get_case(ctx.guild.id, 1) is not None

    async def test_unban_by_id(self, cog, ctx):
        await cog.unban.callback(cog, ctx, user_id=12345, reinvite=False, reason="Appeal")
        assert sent_embeds(ctx)[-1].title == "User Unbanned"

    async def test_massban_confirmed(self, cog, ctx):
        prompt = AsyncMock()
        ctx.send = AsyncMock(return_value=prompt)
        ctx.guild.bulk_ban.return_value = SimpleNamespace(
            banned=[discord.Object(id=111), discord.Object(id=222)], failed=[]
        )
        await cog.massban.callback(cog, ctx, user_ids=[111, 222])
        final = prompt.edit.await_args.kwargs["embed"]
        assert final.title == "Mass Ban Complete"
        assert "2" in final.description


class TestOwnerExtras:
    @pytest.fixture
    def cog(self, bot):
        bot.change_presence = AsyncMock()
        return Owner(bot)

    async def test_status_lifecycle(self, cog, ctx, bot):
        await cog.status_set.callback(cog, ctx, sentence="Testing Tg9")
        bot.change_presence.assert_awaited()
        await cog.status_add.callback(cog, ctx, sentence="Status 2")
        assert "Status 2" in await bot.status_repo.get_all()
        with pytest.raises(UserFacingError):
            await cog.status_add.callback(cog, ctx, sentence="Status 2")
        await cog.status_remove.callback(cog, ctx, sentence="Status 2")
        assert "Status 2" not in await bot.status_repo.get_all()
        await cog.status.callback(cog, ctx)

    async def test_sync_scopes(self, cog, ctx, bot):
        bot.tree = MagicMock()
        bot.tree.sync = AsyncMock(return_value=[])
        await cog.sync.callback(cog, ctx, scope="global")
        await cog.sync.callback(cog, ctx, scope="guild")
        assert bot.tree.sync.await_count == 2

    async def test_reload_single_extension_and_shutdown(self, cog, ctx, bot):
        bot.extensions = {"cogs.fun": MagicMock()}
        bot.reload_extension = AsyncMock()
        await cog.reload_extension.callback(cog, ctx, extension="cogs.fun")
        bot.reload_extension.assert_awaited_once_with("cogs.fun")
        bot.close = AsyncMock()
        await cog.shutdown.callback(cog, ctx)
        bot.close.assert_awaited_once()


class TestSetupAndBuilder:
    async def test_setup_and_settings_open_dashboards(self, bot, ctx):
        cog = Setup(bot)
        await cog.setup.callback(cog, ctx)
        await cog.settings.callback(cog, ctx)
        assert ctx.send.await_count == 2
        assert all(c.kwargs.get("view") is not None for c in ctx.send.await_args_list)

    async def test_builder_and_edit_embed_validation(self, bot, ctx):
        cog = Builder(bot)
        await cog.builder.callback(cog, ctx, title="New Announcement")
        assert ctx.send.await_args.kwargs.get("view") is not None
        ctx.send.reset_mock()
        with pytest.raises(UserFacingError, match="Invalid channel"):
            await cog.edit_embed.callback(cog, ctx, message_id=1)
        ctx.send.assert_not_awaited()
