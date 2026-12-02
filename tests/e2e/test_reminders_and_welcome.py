from __future__ import annotations

from datetime import UTC, datetime, timedelta

import discord.ext.test as dpytest
import pytest
from discord.ext import commands

from core.exceptions import UserFacingError
from tests.e2e.conftest import last_embed, say


@pytest.mark.parametrize(
    "command",
    [
        "remindme nonsense message: hello",
        "remindme 5s message: hello",
        "remindrepeat nonsense message: hello",
        "remindrepeat 30s message: hello",
    ],
)
async def test_reminder_input_validation(e2e_bot, admin, command):
    with pytest.raises(commands.BadArgument):
        await say(f"!{command}", admin)
    assert await e2e_bot.reminder_repo.get_user_reminders(admin.id) == []


async def test_reminders_list_empty_and_default_group(e2e_bot, admin):
    await say("!reminders list", admin)
    assert "do not have any pending" in last_embed().description
    await say("!reminders", admin)
    assert "do not have any pending" in last_embed().description


async def test_remindme_lifecycle(e2e_bot, admin):
    await say("!remindme 10m message: take a break", admin)
    assert last_embed().title == "⏰ Reminder Set!"
    reminders = await e2e_bot.reminder_repo.get_user_reminders(admin.id)
    assert len(reminders) == 1

    await say("!reminders list", admin)
    assert "take a break" in str(last_embed().to_dict())

    await say(f"!reminders delete {reminders[0].id}", admin)
    assert await e2e_bot.reminder_repo.get_user_reminders(admin.id) == []
    with pytest.raises(UserFacingError, match="not found"):
        await say(f"!reminders delete {reminders[0].id}", admin)


async def test_remindrepeat_creates_recurring(e2e_bot, admin):
    await say("!remindrepeat 1h message: stretch", admin)
    assert "Recurring" in last_embed().title
    assert len(await e2e_bot.reminder_repo.get_user_reminders(admin.id)) == 1


async def test_remindme_dm_destination(e2e_bot, admin):
    await say("!remindme 10m message: ping me dm: true", admin)
    assert last_embed().title == "⏰ Reminder Set!"
    [record] = await e2e_bot.reminder_repo.get_user_reminders(admin.id)
    assert record.message == "ping me"
    assert record.channel_id is None


async def test_reminder_cannot_be_deleted_by_other_member(e2e_bot, admin, guild):
    record = await e2e_bot.reminder_repo.create_reminder(
        user_id=admin.id,
        guild_id=guild.id,
        channel_id=guild.text_channels[0].id,
        message="private",
        remind_at=datetime.now(UTC) + timedelta(hours=1),
    )
    with pytest.raises(UserFacingError, match="only delete reminders you created"):
        await say(f"!reminders delete {record.id}", guild.members[2])
    assert await e2e_bot.reminder_repo.get_reminder(record.id) is not None


async def test_owner_can_delete_any_reminder(e2e_bot, admin, guild):
    record = await e2e_bot.reminder_repo.create_reminder(
        user_id=guild.members[2].id,
        guild_id=guild.id,
        channel_id=guild.text_channels[0].id,
        message="theirs",
        remind_at=datetime.now(UTC) + timedelta(hours=1),
    )
    await say(f"!reminders delete {record.id}", admin)
    assert await e2e_bot.reminder_repo.get_reminder(record.id) is None


async def test_worker_delivers_due_reminders_to_channel(e2e_bot, admin, guild):
    channel = guild.text_channels[0]
    await e2e_bot.reminder_repo.create_reminder(
        user_id=admin.id,
        guild_id=guild.id,
        channel_id=channel.id,
        message="stand up",
        remind_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    cog = e2e_bot.get_cog("reminders")
    await cog.reminder_worker.coro(cog)

    delivered = dpytest.get_message()
    assert f"<@{admin.id}>" in delivered.content
    assert delivered.embeds[0].description == "stand up"
    assert await e2e_bot.reminder_repo.get_user_reminders(admin.id) == []


async def test_recurring_broadcast_is_cancelled_when_its_channel_is_gone(e2e_bot, admin, guild):
    record = await e2e_bot.reminder_repo.create_reminder(
        user_id=admin.id,
        guild_id=guild.id,
        channel_id=999,
        message="fallback",
        remind_at=datetime.now(UTC) - timedelta(seconds=5),
        repeat_interval_seconds=3600,
    )
    cog = e2e_bot.get_cog("reminders")
    await cog._deliver_reminder(record, datetime.now(UTC))
    assert await e2e_bot.reminder_repo.get_reminder(record.id) is None


async def test_one_off_reminder_falls_back_to_dm_when_channel_is_gone(e2e_bot, admin, guild):
    record = await e2e_bot.reminder_repo.create_reminder(
        user_id=admin.id,
        guild_id=guild.id,
        channel_id=999,
        message="fallback",
        remind_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    cog = e2e_bot.get_cog("reminders")
    await cog._deliver_reminder(record, datetime.now(UTC))
    assert await e2e_bot.reminder_repo.get_reminder(record.id) is None


async def test_welcome_configuration(e2e_bot, admin, guild):
    channel = guild.text_channels[0]
    await say(f"!welcome channel <#{channel.id}>", admin)
    await say("!welcome message Hi {user}, welcome to {server}", admin)
    settings = await e2e_bot.guild_repo.get(guild.id)
    assert settings.welcome_channel_id == channel.id
    assert settings.welcome_message == "Hi {user}, welcome to {server}"

    await say("!welcome show", admin)
    assert last_embed().title == "Welcome Configuration"
    await say("!welcome test", admin)
    assert dpytest.get_message().content.startswith("Hi ")


async def test_welcome_channel_can_be_cleared(e2e_bot, admin, guild):
    channel = guild.text_channels[0]
    await say(f"!welcome channel <#{channel.id}>", admin)
    assert channel.mention in last_embed().description
    await say("!welcome channel", admin)
    assert "disabled" in last_embed().description
    assert (await e2e_bot.guild_repo.get(guild.id)).welcome_channel_id is None


async def test_welcome_message_view_reset_and_length_limit(e2e_bot, admin, guild):
    await say("!welcome message", admin)
    assert last_embed().title == "Welcome Message"

    await say("!welcome message Hello {user}", admin)
    assert (await e2e_bot.guild_repo.get(guild.id)).welcome_message == "Hello {user}"

    await say("!welcome message reset", admin)
    assert (await e2e_bot.guild_repo.get(guild.id)).welcome_message is None

    with pytest.raises(UserFacingError, match="limited to"):
        await say(f"!welcome message {'x' * 1500}", admin)
    assert (await e2e_bot.guild_repo.get(guild.id)).welcome_message is None


async def test_welcome_overview_shows_channel(e2e_bot, admin, guild):
    channel = guild.text_channels[0]
    await e2e_bot.guild_repo.set_welcome_channel(guild.id, channel.id)
    await say("!welcome", admin)
    assert channel.mention in str(last_embed().to_dict())


async def test_new_member_receives_welcome(e2e_bot, admin, guild):
    channel = guild.text_channels[0]
    await e2e_bot.guild_repo.get_or_create(guild.id)
    await e2e_bot.guild_repo.set_welcome_channel(guild.id, channel.id)
    await e2e_bot.guild_repo.set_welcome_message(guild.id, "Welcome {user}!")
    member = await dpytest.member_join(guild, name="newbie")
    await e2e_bot.get_cog("welcome").on_member_join(member)
    assert member.mention in dpytest.get_message().content
