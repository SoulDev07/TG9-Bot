from __future__ import annotations

import discord
import discord.ext.test as dpytest
import pytest
from discord.ext import commands

from core.exceptions import UserFacingError
from tests.e2e.conftest import last_embed, last_message, say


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


async def test_edit_group_overview(e2e_bot, admin):
    await say("!edit", admin)
    assert last_embed().title == "Invalid Subcommand"


async def test_edit_message_changes_bot_message(e2e_bot, admin, guild):
    sent = await guild.text_channels[0].send("original")
    await say(f"!edit message {sent.id} content: updated text", admin)
    assert last_embed().title == "Message Edited"
    assert (await guild.text_channels[0].fetch_message(sent.id)).content == "updated text"


async def test_edit_message_refuses_foreign_and_missing_messages(e2e_bot, admin, guild):
    foreign = await dpytest.message("not mine", member=guild.members[2])
    with pytest.raises(UserFacingError, match="only edit messages sent by me"):
        await say(f"!edit message {foreign.id} content: hijack", admin)

    with pytest.raises(UserFacingError, match="was not found"):
        await say("!edit message 424242 content: whatever", admin)


async def test_edit_embed_opens_builder_for_bot_embed(e2e_bot, admin, guild):
    sent = await guild.text_channels[0].send(embed=discord.Embed(title="Rules"))
    await say(f"!edit embed {sent.id}", admin)
    message = last_message()
    assert "Editing Embed" in message.content
    assert message.embeds[0].title == "Rules"


async def test_edit_embed_rejects_messages_without_embeds(e2e_bot, admin, guild):
    sent = await guild.text_channels[0].send("plain")
    with pytest.raises(UserFacingError, match="does not contain any embeds"):
        await say(f"!edit embed {sent.id}", admin)


async def test_edit_embed_refuses_foreign_messages(e2e_bot, admin, guild):
    foreign = await dpytest.message("not mine", member=guild.members[2])
    with pytest.raises(UserFacingError, match="only edit messages sent by me"):
        await say(f"!edit embed {foreign.id}", admin)


@pytest.fixture
def confirm_choice(monkeypatch):
    choice = {"value": True}

    async def wait(self, timeout=None):
        self.value = choice["value"]

    monkeypatch.setattr("views.confirm.ConfirmView.wait", wait)
    return choice


async def test_data_delete_erases_guild_data_when_confirmed(e2e_bot, admin, guild, confirm_choice):
    await e2e_bot.guild_repo.get_or_create(guild.id)
    await e2e_bot.guild_repo.add_role(guild.id, 5, "mod")

    await say("!data delete", admin)

    assert await e2e_bot.guild_repo.get_roles(guild.id, "mod") == set()
    assert await e2e_bot.guild_repo.get(guild.id) is None


async def test_data_delete_keeps_data_when_cancelled(e2e_bot, admin, guild, confirm_choice):
    confirm_choice["value"] = False
    await e2e_bot.guild_repo.get_or_create(guild.id)
    await e2e_bot.guild_repo.add_role(guild.id, 5, "mod")

    await say("!data delete", admin)

    assert await e2e_bot.guild_repo.get_roles(guild.id, "mod") == {5}
