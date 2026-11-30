from __future__ import annotations

import discord.ext.test as dpytest
import pytest
from discord.ext import commands

from core.exceptions import UserFacingError
from tests.e2e.conftest import last_embed, say


async def test_userinfo_defaults_to_author(e2e_bot, admin):
    await say("!userinfo", admin)
    embed = last_embed()
    assert embed.title == f"User Info: {admin.display_name}"
    assert str(admin.id) in str(embed.to_dict())


async def test_userinfo_for_another_member_lists_roles(e2e_bot, admin, target):
    await say(f"!userinfo <@{target.id}>", admin)
    embed = last_embed()
    assert target.display_name in embed.title
    assert "Roles" in str(embed.to_dict())


async def test_avatar_and_serverinfo(e2e_bot, admin, guild):
    await say("!avatar", admin)
    assert last_embed().title
    await say("!serverinfo", admin)
    embed = last_embed()
    assert embed.title == f"Server Info: {guild.name}"
    assert "Members" in str(embed.to_dict())


async def test_poll_posts_poll(e2e_bot, admin):
    await say('!poll "Pizza or pasta?" "Pizza|Pasta" 2', admin)
    # dpytest does not model message polls; the payload itself is covered by unit tests.
    assert dpytest.get_message() is not None


async def test_poll_rejects_single_answer(e2e_bot, admin):
    with pytest.raises(commands.BadArgument):
        await say('!poll "Pizza?" Only', admin)


async def test_support_server_without_link(e2e_bot, admin):
    e2e_bot.config.invite_link = ""
    await say("!server", admin)
    assert "not configured" in dpytest.get_message().content


async def test_support_server_sends_dm_with_link(e2e_bot, admin):
    e2e_bot.config.invite_link = "https://discord.gg/example"
    await say("!server", admin)
    assert "https://discord.gg/example" in str(dpytest.get_message().embeds[0].to_dict())
    assert "private message" in dpytest.get_message().content


async def test_prefix_change_denied_without_permission(e2e_bot, guild):
    dpytest.backend.update_role(guild.default_role, permissions=0)
    with pytest.raises(UserFacingError) as raised:
        await say("!prefix ?", guild.members[2])
    assert raised.value.title == "Permission Denied"


async def test_prefix_length_is_validated(e2e_bot, admin):
    with pytest.raises(UserFacingError) as raised:
        await say("!prefix " + "x" * 11, admin)
    assert raised.value.title == "Invalid Prefix"
