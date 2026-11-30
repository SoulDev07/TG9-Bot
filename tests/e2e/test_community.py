from __future__ import annotations

import discord.ext.test as dpytest
import pytest

from core.exceptions import UserFacingError
from tests.e2e.conftest import last_embed, say


async def test_warn_creates_warning_and_case(e2e_bot, admin, target):
    guild_id, user_id = target.guild.id, target.id
    await say(f"!warn <@{user_id}> spamming links", admin)
    assert "Warn" in last_embed().title
    assert len(await e2e_bot.case_repo.get_cases_for_user(guild_id, user_id)) == 1

    await say(f"!warnings user <@{user_id}>", admin)
    assert "spamming links" in str(last_embed().to_dict())


async def test_warning_pardon_unknown_id(e2e_bot, admin):
    with pytest.raises(UserFacingError, match="not found"):
        await say("!warnings pardon 999", admin)


async def test_warning_settings_roundtrip(e2e_bot, admin, guild):
    await say("!warnset decay 7", admin)
    assert last_embed().title == "Warning Decay Updated"
    assert (await e2e_bot.warning_repo.get_settings(guild.id)).decay_days == 7

    await say("!warnset action set 3 kick", admin)
    assert last_embed().title == "Action Threshold Configured"
    actions = {a.points: a.action for a in await e2e_bot.warning_repo.get_actions(guild.id)}
    assert actions[3] == "kick"
    await say("!warnset action list", admin)
    assert "kick" in str(last_embed().to_dict()).lower()
    await say("!warnset action delete 3", admin)
    assert last_embed().title == "Threshold Removed"
    with pytest.raises(UserFacingError, match="No action threshold"):
        await say("!warnset action delete 3", admin)

    await say("!warnset reason set flooding 2 Flooding", admin)
    assert last_embed().title == "Reason Preset Configured"
    assert (await e2e_bot.warning_repo.get_reason(guild.id, "flooding")) is not None
    await say("!warnset reason list", admin)
    assert "Flooding" in str(last_embed().to_dict())
    await say("!warnset reason delete flooding", admin)
    assert last_embed().title == "Reason Deleted"
    assert await e2e_bot.warning_repo.get_reason(guild.id, "flooding") is None


async def test_case_lookup_and_edit(e2e_bot, admin, target):
    await say(f"!timeout <@{target.id}> 5m first", admin)
    await say("!case edit 1 updated reason", admin)
    assert last_embed().title == "Case Updated"
    case = await e2e_bot.case_repo.get_case(target.guild.id, 1)
    assert case.reason == "updated reason"

    await say("!case view 1", admin)
    # Components V2 cards are not modelled by dpytest; card text is covered by unit tests.
    assert dpytest.get_message() is not None
    await say(f"!cases user <@{target.id}>", admin)
    assert (
        str(target.id) in str(last_embed().to_dict()) or "Moderation History" in last_embed().title
    )


async def test_case_view_missing(e2e_bot, admin):
    with pytest.raises(UserFacingError, match="#42"):
        await say("!case view 42", admin)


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


async def test_new_member_receives_welcome(e2e_bot, admin, guild):
    channel = guild.text_channels[0]
    await e2e_bot.guild_repo.get_or_create(guild.id)
    await e2e_bot.guild_repo.set_welcome_channel(guild.id, channel.id)
    await e2e_bot.guild_repo.set_welcome_message(guild.id, "Welcome {user}!")
    member = await dpytest.member_join(guild, name="newbie")
    await e2e_bot.get_cog("welcome").on_member_join(member)
    assert member.mention in dpytest.get_message().content
