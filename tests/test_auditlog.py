"""Tests for passive server event audit logging (repo, service, cog, view, and transfer)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from cogs.auditlog import AuditLog
from core.auditlog import AUDITLOG_EVENTS
from services.auditlog import AuditLogService, truncate
from services.settings_transfer import apply_plan, export_settings, parse_settings, plan_import
from tests.helpers import FakeGuild, FakeRole, make_member
from views.auditlog import AuditLogEventsView


def _make_text_channel(channel_id: int, *, send: bool = True, embed: bool = True) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.name = f"chan-{channel_id}"
    channel.mention = f"<#{channel_id}>"
    channel.permissions_for.return_value = SimpleNamespace(
        send_messages=send,
        embed_links=embed,
    )
    channel.send = AsyncMock()
    return channel


async def test_auditlog_repository_defaults_and_toggles(bot, guild: FakeGuild) -> None:
    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")

    events = await bot.guild_repo.get_auditlog_events(guild.id)
    assert set(events) == set(AUDITLOG_EVENTS)
    assert all(events.values())

    await bot.guild_repo.set_auditlog_channel(guild.id, 999)
    settings = await bot.guild_repo.get(guild.id)
    assert settings is not None
    assert settings.auditlog_channel_id == 999

    await bot.guild_repo.set_auditlog_event(guild.id, "message_edit", False)
    assert await bot.guild_repo.is_auditlog_event_enabled(guild.id, "message_edit") is False
    assert await bot.guild_repo.is_auditlog_event_enabled(guild.id, "message_delete") is True

    await bot.guild_repo.set_all_auditlog_events(guild.id, dict.fromkeys(AUDITLOG_EVENTS, False))
    assert not any((await bot.guild_repo.get_auditlog_events(guild.id)).values())

    await bot.guild_repo.delete_guild_data(guild.id)
    assert await bot.guild_repo.get(guild.id) is None


async def test_auditlog_service_respects_channel_module_and_event_toggles(
    bot, guild: FakeGuild
) -> None:
    service = AuditLogService(bot)
    log_channel = _make_text_channel(500)
    guild.channels[500] = log_channel
    guild.get_channel_or_thread = lambda cid: guild.channels.get(cid)

    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
    assert await service.log_event(guild, "message_delete", title="Deleted") is False

    await bot.guild_repo.set_auditlog_channel(guild.id, 500)
    assert await service.log_event(guild, "message_delete", title="Deleted") is True
    assert log_channel.send.await_count == 1

    await bot.guild_repo.set_auditlog_event(guild.id, "message_delete", False)
    assert await service.log_event(guild, "message_delete", title="Deleted") is False

    await bot.guild_repo.set_auditlog_event(guild.id, "message_delete", True)
    await bot.guild_repo.set_module_enabled(guild.id, "auditlog", False)
    assert await service.log_event(guild, "message_delete", title="Deleted") is False


async def test_auditlog_cog_listeners_log_expected_events(bot, guild: FakeGuild) -> None:
    log_channel = _make_text_channel(500)
    chat_channel = _make_text_channel(501)
    guild.channels[500] = log_channel
    guild.channels[501] = chat_channel
    guild.get_channel_or_thread = lambda cid: guild.channels.get(cid)

    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
    await bot.guild_repo.set_auditlog_channel(guild.id, 500)
    cog = AuditLog(bot)

    author = make_member(42, guild=guild)
    before_msg = SimpleNamespace(
        id=10,
        guild=guild,
        channel=chat_channel,
        author=author,
        content="hello",
        jump_url="https://x",
    )
    after_msg = SimpleNamespace(
        id=10,
        guild=guild,
        channel=chat_channel,
        author=author,
        content="hello",
        jump_url="https://x",
    )
    await cog.on_message_edit(before_msg, after_msg)
    assert log_channel.send.await_count == 0  # unchanged content ignored

    after_msg.content = "edited"
    await cog.on_message_edit(before_msg, after_msg)
    assert log_channel.send.await_count == 1

    # Messages inside the auditlog channel itself must not trigger feedback loops
    audit_msg = SimpleNamespace(
        id=11, guild=guild, channel=log_channel, author=author, content="secret", attachments=[]
    )
    await cog.on_message_delete(audit_msg)
    assert log_channel.send.await_count == 1

    # Nickname and role updates
    before_member = make_member(42, guild=guild, roles=[FakeRole(0), FakeRole(5, role_id=55)])
    before_member.nick = "OldNick"
    after_member = make_member(42, guild=guild, roles=[FakeRole(0), FakeRole(6, role_id=66)])
    after_member.nick = "NewNick"
    await cog.on_member_update(before_member, after_member)
    assert log_channel.send.await_count == 3

    # Member join
    author.created_at = datetime.now(UTC)
    await cog.on_member_join(author)
    assert log_channel.send.await_count == 4


async def test_auditlog_events_view_toggles_and_bulk_actions(bot, guild: FakeGuild) -> None:
    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
    view = AuditLogEventsView(bot=bot, guild=guild, invoker_id=1)
    await view.initialize()

    interaction = MagicMock(spec=discord.Interaction)
    interaction.response = MagicMock()
    interaction.response.edit_message = AsyncMock()

    await view.toggle_event(interaction, "message_edit")
    assert await bot.guild_repo.is_auditlog_event_enabled(guild.id, "message_edit") is False

    await view.set_all(interaction, False)
    assert not any((await bot.guild_repo.get_auditlog_events(guild.id)).values())

    await view.set_all(interaction, True)
    assert all((await bot.guild_repo.get_auditlog_events(guild.id)).values())


async def test_settings_transfer_roundtrips_auditlog(bot, guild: FakeGuild) -> None:
    log_channel = _make_text_channel(500)
    guild.channels[500] = log_channel
    guild.text_channels = [log_channel]
    guild.roles = []

    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
    await bot.guild_repo.set_auditlog_channel(guild.id, 500)
    await bot.guild_repo.set_auditlog_event(guild.id, "member_join", False)

    payload = await export_settings(bot, guild)
    doc = parse_settings(payload)
    assert doc.auditlog_channel is not None
    assert doc.auditlog_channel.id == 500
    assert doc.auditlog_events["member_join"] is False

    # Reset and re-apply
    await bot.guild_repo.set_auditlog_channel(guild.id, None)
    await bot.guild_repo.set_auditlog_event(guild.id, "member_join", True)
    plan = plan_import(guild, doc)
    await apply_plan(bot, guild, plan)

    settings = await bot.guild_repo.get(guild.id)
    assert settings is not None
    assert settings.auditlog_channel_id == 500
    assert await bot.guild_repo.is_auditlog_event_enabled(guild.id, "member_join") is False


def test_truncate_helper() -> None:
    assert truncate("   ") == "*Empty*"
    assert truncate("hello", limit=10) == "hello"
    assert truncate("abcdefghij", limit=5) == "abcd…"
