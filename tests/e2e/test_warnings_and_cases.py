from __future__ import annotations

from types import SimpleNamespace

import discord.ext.test as dpytest
import pytest
from discord.ext import commands

from cogs.warnings import warning_reason_autocomplete
from core.exceptions import UserFacingError
from tests.e2e.conftest import last_embed, say


async def test_warn_creates_warning_and_case(e2e_bot, admin, target):
    guild_id, user_id = target.guild.id, target.id
    await say(f"!warn <@{user_id}> spamming links", admin)
    assert "Warn" in last_embed().title
    assert len(await e2e_bot.case_repo.get_cases_for_user(guild_id, user_id)) == 1

    await say(f"!warnings user <@{user_id}>", admin)
    assert "spamming links" in str(last_embed().to_dict())


async def test_warn_without_points_uses_default(e2e_bot, admin, target):
    await say(f"!warn <@{target.id}> being rude", admin)
    assert "+1" in str(last_embed().to_dict())


async def test_warn_with_threshold_escalation(e2e_bot, admin, target):
    guild_id, user_id = target.guild.id, target.id
    await e2e_bot.warning_repo.set_action(guild_id, 2, "kick")
    await say(f"!warn <@{user_id}> 2 repeated spam", admin)
    embed = last_embed()
    assert embed.title == "User Warned!"
    assert "Automated Escalation" in str(embed.to_dict())
    actions = [c.action for c in await e2e_bot.case_repo.get_cases_for_user(guild_id, user_id)]
    assert "kick" in actions


async def test_warning_pardon_keeps_the_record_but_removes_its_points(e2e_bot, admin, target):
    guild_id, user_id = target.guild.id, target.id
    await say(f"!warn <@{user_id}> oops", admin)
    last_embed()
    [record] = await e2e_bot.warning_repo.get_warnings(guild_id, user_id)
    await say(f"!warnings pardon {record.id}", admin)
    assert last_embed().title == "Warning Pardoned"

    [kept] = await e2e_bot.warning_repo.get_warnings(guild_id, user_id)
    assert kept.is_pardoned
    assert await e2e_bot.warning_repo.get_active_points(guild_id, user_id) == 0
    actions = [c.action for c in await e2e_bot.case_repo.get_cases_for_user(guild_id, user_id)]
    assert "pardon" in actions


async def test_warning_pardon_unknown_id(e2e_bot, admin):
    with pytest.raises(UserFacingError, match="not found"):
        await say("!warnings pardon 999", admin)


async def test_warnings_for_clean_member(e2e_bot, admin, target):
    await say(f"!warnings user <@{target.id}>", admin)
    assert "no recorded warnings" in last_embed().description


async def test_warnings_group_overview(e2e_bot, admin):
    await say("!warnings", admin)
    assert last_embed().title == "Warning Management"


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


async def test_warnset_overview_reports_decay(e2e_bot, admin):
    await say("!warnset", admin)
    embed = last_embed()
    assert embed.title == "Warning System Configuration"
    assert "30 days" in embed.description


async def test_warnset_decay_zero_means_permanent(e2e_bot, admin, guild):
    await say("!warnset decay 0", admin)
    assert "never expire" in last_embed().description
    assert (await e2e_bot.warning_repo.get_settings(guild.id)).decay_days == 0
    await say("!warnset", admin)
    assert "Permanent" in last_embed().description


async def test_warnset_decay_rejects_negative(e2e_bot, admin, guild):
    with pytest.raises(commands.RangeError):
        await say("!warnset decay -3", admin)
    assert (await e2e_bot.warning_repo.get_settings(guild.id)).decay_days == 30


async def test_action_group_defaults_to_listing(e2e_bot, admin):
    await say("!warnset action", admin)
    embed = last_embed()
    assert embed.title.startswith("Warning Action Thresholds")
    assert "3 points" in embed.description


async def test_action_set_validates_points_and_duration(e2e_bot, admin, guild):
    with pytest.raises(commands.RangeError):
        await say("!warnset action set 0 kick", admin)
    with pytest.raises(commands.BadArgument, match="Could not read"):
        await say("!warnset action set 4 timeout soon", admin)
    assert 4 not in {a.points for a in await e2e_bot.warning_repo.get_actions(guild.id)}


async def test_timeout_action_defaults_to_one_hour(e2e_bot, admin, guild):
    await say("!warnset action set 4 timeout", admin)
    assert "TIMEOUT" in last_embed().description
    actions = {a.points: a for a in await e2e_bot.warning_repo.get_actions(guild.id)}
    assert actions[4].duration_seconds == 3600


async def test_timeout_action_accepts_custom_duration(e2e_bot, admin, guild):
    await say("!warnset action set 4 timeout 2d", admin)
    actions = {a.points: a for a in await e2e_bot.warning_repo.get_actions(guild.id)}
    assert actions[4].duration_seconds == 2 * 86400


async def test_reason_group_defaults_to_listing(e2e_bot, admin):
    await say("!warnset reason", admin)
    assert last_embed().title.startswith("Warning Reasons")


async def test_long_warning_history_is_paginated(e2e_bot, admin, target):
    guild_id, user_id = target.guild.id, target.id
    for i in range(7):
        await e2e_bot.warning_repo.create_warning(guild_id, user_id, admin.id, f"reason {i}")
    await say(f"!warnings user <@{user_id}>", admin)
    message = dpytest.get_message()
    assert message.embeds
    assert "reason" in str(message.embeds[0].to_dict())


async def test_reason_autocomplete_filters_by_text(e2e_bot, guild):
    interaction = SimpleNamespace(guild=guild, client=e2e_bot)
    choices = await warning_reason_autocomplete(interaction, "spam")
    assert choices and all("spam" in c.value for c in choices)
    assert await warning_reason_autocomplete(SimpleNamespace(guild=None, client=e2e_bot), "") == []


async def test_case_group_overviews(e2e_bot, admin):
    await say("!case", admin)
    assert last_embed().title == "ModLog Case Management"
    await say("!cases", admin)
    assert last_embed().title == "Moderation Case Search"


async def test_case_lookup_and_edit(e2e_bot, admin, target):
    await say(f"!timeout <@{target.id}> 5m first", admin)
    await say("!case edit 1 updated reason", admin)
    assert last_embed().title == "Case Updated"
    case = await e2e_bot.case_repo.get_case(target.guild.id, 1)
    assert case.reason == "updated reason"

    await say("!case view 1", admin)
    assert dpytest.get_message() is not None
    await say(f"!cases user <@{target.id}>", admin)
    assert (
        str(target.id) in str(last_embed().to_dict()) or "Moderation History" in last_embed().title
    )


async def test_case_view_missing(e2e_bot, admin):
    with pytest.raises(UserFacingError, match="#42"):
        await say("!case view 42", admin)


async def test_case_view_shows_recorded_case(e2e_bot, admin, target):
    await e2e_bot.case_repo.create_case(
        guild_id=target.guild.id,
        action="warn",
        user_id=target.id,
        moderator_id=admin.id,
        reason="Rule 4",
    )
    await say("!case view 1", admin)
    assert dpytest.get_message() is not None


async def test_cases_user_without_history(e2e_bot, admin, target):
    await say(f"!cases user <@{target.id}>", admin)
    assert "No moderation cases" in last_embed().description
