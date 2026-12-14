"""Tests for passive server event audit logging (repo, service, cog, view, and transfer)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from cogs.auditlog import AuditLog
from core.auditlog import AUDITLOG_EVENTS
from services.auditlog import AuditLogService, truncate_field
from services.settings_transfer import apply_plan, export_settings, parse_settings, plan_import
from tests.helpers import MODERATOR_ID, FakeGuild, FakeRole, make_context, make_member
from views.auditlog import AuditBulkButton, AuditEventToggleButton, AuditLogEventsView


def _make_text_channel(
    channel_id: int, *, guild: FakeGuild | None = None, send: bool = True, embed: bool = True
) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.guild = guild
    channel.name = f"chan-{channel_id}"
    channel.mention = f"<#{channel_id}>"
    channel.category = None
    channel.topic = None
    channel.slowmode_delay = 0
    channel.nsfw = False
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


async def test_auditlog_service_respects_toggles_permissions_and_http_errors(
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

    # Missing send_messages or embed_links suppresses delivery cleanly
    log_channel.permissions_for.return_value = SimpleNamespace(
        send_messages=True, embed_links=False
    )
    assert await service.log_event(guild, "message_delete", title="Deleted") is False

    # HTTPException during send is caught and returns False
    log_channel.permissions_for.return_value = SimpleNamespace(send_messages=True, embed_links=True)
    log_channel.send.side_effect = discord.HTTPException(MagicMock(status=500), "boom")
    assert await service.log_event(guild, "message_delete", title="Deleted") is False
    log_channel.send.side_effect = None

    await bot.guild_repo.set_auditlog_event(guild.id, "message_delete", False)
    assert await service.log_event(guild, "message_delete", title="Deleted") is False

    await bot.guild_repo.set_auditlog_event(guild.id, "message_delete", True)
    await bot.guild_repo.set_module_enabled(guild.id, "auditlog", False)
    assert await service.log_event(guild, "message_delete", title="Deleted") is False


async def test_auditlog_commands_configure_channel_and_open_view(bot, guild: FakeGuild) -> None:
    cog = AuditLog(bot)
    channel = _make_text_channel(500)
    guild.channels[500] = channel
    ctx = make_context(bot, guild, make_member(MODERATOR_ID, position=50))

    await cog.auditlog_channel.callback(cog, ctx, channel)
    settings = await bot.guild_repo.get(guild.id)
    assert settings is not None
    assert settings.auditlog_channel_id == 500

    await cog.auditlog_channel.callback(cog, ctx, None)
    settings = await bot.guild_repo.get(guild.id)
    assert settings is not None
    assert settings.auditlog_channel_id is None

    await cog.auditlog_events.callback(cog, ctx)
    assert isinstance(ctx.send.call_args.kwargs["view"], AuditLogEventsView)
    assert ctx.send.call_args.kwargs["ephemeral"] is True


async def test_auditlog_cog_message_and_member_listeners(bot, guild: FakeGuild) -> None:
    log_channel = _make_text_channel(500)
    chat_channel = _make_text_channel(501)
    guild.channels[500] = log_channel
    guild.channels[501] = chat_channel
    guild.get_channel_or_thread = lambda cid: guild.channels.get(cid)

    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
    await bot.guild_repo.set_auditlog_channel(guild.id, 500)
    cog = AuditLog(bot)

    author = make_member(42, guild=guild, roles=[FakeRole(0), FakeRole(5, role_id=55)])
    author.created_at = datetime.now(UTC)
    author.joined_at = datetime.now(UTC)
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
    assert log_channel.send.await_count == 0

    after_msg.content = "edited"
    await cog.on_message_edit(before_msg, after_msg)
    assert log_channel.send.await_count == 1

    # Delete with attachment in normal channel logs; delete in auditlog channel is ignored
    deleted_msg = SimpleNamespace(
        id=11,
        guild=guild,
        channel=chat_channel,
        author=author,
        content="bye",
        attachments=[SimpleNamespace(filename="proof.png")],
    )
    await cog.on_message_delete(deleted_msg)
    assert log_channel.send.await_count == 2
    assert "proof.png" in log_channel.send.call_args.kwargs["embed"].fields[1].value

    audit_msg = SimpleNamespace(
        id=12, guild=guild, channel=log_channel, author=author, content="secret", attachments=[]
    )
    await cog.on_message_delete(audit_msg)
    assert log_channel.send.await_count == 2

    # Bulk delete with >5 messages truncates sample list
    bulk = [
        SimpleNamespace(guild=guild, channel=chat_channel, author=author, content=f"msg {i}")
        for i in range(7)
    ]
    await cog.on_bulk_message_delete(bulk)
    assert log_channel.send.await_count == 3
    assert "2 more" in log_channel.send.call_args.kwargs["embed"].fields[0].value

    # Nickname and role updates + member join/leave
    before_member = make_member(42, guild=guild, roles=[FakeRole(0), FakeRole(5, role_id=55)])
    before_member.nick = "OldNick"
    after_member = make_member(42, guild=guild, roles=[FakeRole(0), FakeRole(6, role_id=66)])
    after_member.nick = "NewNick"
    await cog.on_member_update(before_member, after_member)
    await cog.on_member_join(author)
    await cog.on_member_remove(author)
    assert log_channel.send.await_count == 7


async def test_auditlog_cog_role_and_channel_listeners(bot, guild: FakeGuild) -> None:
    log_channel = _make_text_channel(500)
    guild.channels[500] = log_channel
    guild.get_channel_or_thread = lambda cid: guild.channels.get(cid)

    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
    await bot.guild_repo.set_auditlog_channel(guild.id, 500)
    cog = AuditLog(bot)

    role_before = SimpleNamespace(
        id=70,
        guild=guild,
        name="Member",
        mention="<@&70>",
        color=discord.Color.default(),
        hoist=False,
        mentionable=False,
        permissions=discord.Permissions.none(),
    )
    role_after_noop = SimpleNamespace(**vars(role_before))
    role_after_changed = SimpleNamespace(**{**vars(role_before), "name": "VIP", "hoist": True})

    await cog.on_guild_role_create(role_before)
    await cog.on_guild_role_delete(role_before)
    await cog.on_guild_role_update(role_before, role_after_noop)
    await cog.on_guild_role_update(role_before, role_after_changed)
    assert log_channel.send.await_count == 3

    chan_before = _make_text_channel(800, guild=guild)
    chan_after_noop = _make_text_channel(800, guild=guild)
    chan_after_changed = _make_text_channel(800, guild=guild)
    chan_after_changed.name = "renamed"
    chan_after_changed.slowmode_delay = 10

    await cog.on_guild_channel_create(chan_before)
    await cog.on_guild_channel_delete(chan_before)
    await cog.on_guild_channel_update(chan_before, chan_after_noop)
    await cog.on_guild_channel_update(chan_before, chan_after_changed)
    assert log_channel.send.await_count == 6


async def test_auditlog_events_view_button_callbacks(bot, guild: FakeGuild) -> None:
    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
    view = AuditLogEventsView(bot=bot, guild=guild, invoker_id=1)
    await view.initialize()

    interaction = MagicMock(spec=discord.Interaction)
    interaction.response = MagicMock()
    interaction.response.edit_message = AsyncMock()

    toggle_btn = next(
        item
        for item in view.children
        if isinstance(item, AuditEventToggleButton) and item.event_key == "message_edit"
    )
    await toggle_btn.callback(interaction)
    assert await bot.guild_repo.is_auditlog_event_enabled(guild.id, "message_edit") is False

    disable_btn = next(
        item
        for item in view.children
        if isinstance(item, AuditBulkButton) and item.enable_all is False
    )
    await disable_btn.callback(interaction)
    assert not any((await bot.guild_repo.get_auditlog_events(guild.id)).values())

    enable_btn = next(
        item
        for item in view.children
        if isinstance(item, AuditBulkButton) and item.enable_all is True
    )
    await enable_btn.callback(interaction)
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

    await bot.guild_repo.set_auditlog_channel(guild.id, None)
    await bot.guild_repo.set_auditlog_event(guild.id, "member_join", True)
    plan = plan_import(guild, doc)
    await apply_plan(bot, guild, plan)

    settings = await bot.guild_repo.get(guild.id)
    assert settings is not None
    assert settings.auditlog_channel_id == 500
    assert await bot.guild_repo.is_auditlog_event_enabled(guild.id, "member_join") is False


def test_truncate_field_helper() -> None:
    assert truncate_field("   ") == "*Empty*"
    assert truncate_field("hello", limit=10) == "hello"
    assert truncate_field("abcdefghij", limit=5) == "abcd…"
