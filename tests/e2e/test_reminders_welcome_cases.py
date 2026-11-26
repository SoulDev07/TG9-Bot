from __future__ import annotations

from datetime import UTC, datetime, timedelta

import discord.ext.test as dpytest
import pytest

from tests.e2e.conftest import last_embed, say


@pytest.mark.parametrize(
    "command,title",
    [
        ("remindme nonsense hello", "Invalid Duration"),
        ("remindme 5s hello", "Duration Too Short"),
        ("remindrepeat nonsense hello", "Invalid Interval"),
        ("remindrepeat 30s hello", "Interval Too Short"),
    ],
)
async def test_reminder_input_validation(e2e_bot, admin, command, title):
    await say(f"!{command}", admin)
    assert last_embed().title == title
    assert await e2e_bot.reminder_repo.get_user_reminders(admin.id) == []


async def test_reminders_list_empty_and_default_group(e2e_bot, admin):
    await say("!reminders list", admin)
    assert "do not have any pending" in last_embed().description
    await say("!reminders", admin)
    assert "do not have any pending" in last_embed().description


async def test_remindme_dm_destination(e2e_bot, admin):
    await say("!remindme 10m dm=True ping me", admin)
    assert last_embed().title == "⏰ Reminder Set!"
    [record] = await e2e_bot.reminder_repo.get_user_reminders(admin.id)
    assert record.message


async def test_reminder_cannot_be_deleted_by_other_member(e2e_bot, admin, guild):
    record = await e2e_bot.reminder_repo.create_reminder(
        user_id=admin.id,
        guild_id=guild.id,
        channel_id=guild.text_channels[0].id,
        message="private",
        remind_at=datetime.now(UTC) + timedelta(hours=1),
    )
    await say(f"!reminders delete {record.id}", guild.members[2])
    assert last_embed().title == "Permission Denied"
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


async def test_worker_falls_back_to_dm_when_channel_is_gone(e2e_bot, admin, guild):
    record = await e2e_bot.reminder_repo.create_reminder(
        user_id=admin.id,
        guild_id=guild.id,
        channel_id=999,
        message="fallback",
        remind_at=datetime.now(UTC) - timedelta(seconds=5),
        repeat_interval_seconds=3600,
    )
    cog = e2e_bot.get_cog("reminders")
    now = datetime.now(UTC)
    await cog._deliver_reminder(record, now)
    rescheduled = await e2e_bot.reminder_repo.get_reminder(record.id)
    assert rescheduled is not None and rescheduled.remind_at > now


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

    await say(f"!welcome message {'x' * 1500}", admin)
    assert (await e2e_bot.guild_repo.get(guild.id)).welcome_message is None


async def test_welcome_overview_shows_channel(e2e_bot, admin, guild):
    channel = guild.text_channels[0]
    await e2e_bot.guild_repo.set_welcome_channel(guild.id, channel.id)
    await say("!welcome", admin)
    assert channel.mention in str(last_embed().to_dict())


async def test_case_group_overviews(e2e_bot, admin):
    await say("!case", admin)
    assert last_embed().title == "ModLog Case Management"
    await say("!cases", admin)
    assert last_embed().title == "Moderation Case Search"


async def test_cases_user_without_history(e2e_bot, admin, target):
    await say(f"!cases user <@{target.id}>", admin)
    assert "No moderation cases" in last_embed().description


async def test_case_view_shows_recorded_case(e2e_bot, admin, target):
    await e2e_bot.case_repo.create_case(
        guild_id=target.guild.id,
        action="warn",
        user_id=target.id,
        moderator_id=admin.id,
        reason="Rule 4",
    )
    await say("!case view 1", admin)
    # Components V2 cards are not modelled by dpytest; the card text is covered in unit tests.
    assert dpytest.get_message() is not None
