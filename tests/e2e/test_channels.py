from __future__ import annotations

import discord.ext.test as dpytest
import pytest

from tests.e2e.conftest import last_embed, say


async def announced_message():
    messages = []
    while True:
        try:
            messages.append(dpytest.get_message())
        except Exception:
            break
    return messages


async def test_announce_as_embed(e2e_bot, admin, guild):
    channel = guild.text_channels[0]
    await say(f"!announce <#{channel.id}> Maintenance tonight", admin)
    messages = await announced_message()
    assert messages[0].embeds[0].description == "Maintenance tonight"
    assert messages[-1].embeds[0].title == "Announcement Delivered"


async def invoke_announce(bot, channel, author, **kwargs):
    ctx = await bot.get_context(await channel.send("probe"))
    ctx.author = author
    await announced_message()
    cog = bot.get_cog("moderation")
    await cog.announce.callback(cog, ctx, channel, **kwargs)


async def test_announce_rejects_bad_ping_option(e2e_bot, admin, guild):
    await invoke_announce(e2e_bot, guild.text_channels[0], admin, message="hi", ping="nobody")
    assert last_embed().title == "Invalid Ping Option"


async def test_announce_everyone_requires_permission(e2e_bot, guild):
    dpytest.backend.update_role(guild.default_role, permissions=0)
    plain = guild.members[2]
    await invoke_announce(e2e_bot, guild.text_channels[0], plain, message="hi", ping="everyone")
    assert last_embed().title == "Permission Denied"


async def test_announce_plain_text_with_ping(e2e_bot, admin, guild):
    await invoke_announce(
        e2e_bot, guild.text_channels[0], admin, message="hi", ping="here", as_embed=False
    )
    messages = await announced_message()
    assert "## Server Announcement" in messages[0].content
    assert messages[0].content.startswith("@here")


@pytest.mark.parametrize(
    "arg,title",
    [("abc", "Invalid Duration Format"), ("99999", "Invalid Duration")],
)
async def test_slowmode_validation(e2e_bot, admin, arg, title):
    await say(f"!slowmode {arg}", admin)
    assert last_embed().title == title


async def test_slowmode_status(e2e_bot, admin):
    await say("!slowmode", admin)
    assert last_embed().title == "Slowmode Status"


async def test_selfroles_menu_and_post(e2e_bot, admin, guild):
    await say("!selfroles", admin)
    assert last_embed().title == "No Self-Roles Configured"

    role = dpytest.backend.make_role("Gamer", guild, permissions=0)
    await say(f"!selfrole add <@&{role.id}>", admin)
    await announced_message()

    await say("!selfroles", admin)
    assert dpytest.get_message() is not None

    await say("!selfrole post", admin)
    messages = await announced_message()
    assert messages[0].embeds[0].title == "🎭 Self-Assignable Roles"
    assert messages[-1].embeds[0].title == "Role Card Posted"


async def test_selfrole_add_rejects_dangerous_roles(e2e_bot, admin, guild):
    risky = dpytest.backend.make_role("Risky", guild, permissions=8)
    await say(f"!selfrole add <@&{risky.id}>", admin)
    assert last_embed().title == "Security Warning"
    assert await e2e_bot.guild_repo.get_roles(guild.id, "selfrole") == set()


async def test_selfrole_add_rejects_roles_above_author(e2e_bot, admin, guild):
    high = dpytest.backend.make_role("High", guild, permissions=0)
    high.position = 7
    await say(f"!selfrole add <@&{high.id}>", admin)
    assert last_embed().title == "Role Hierarchy Error"


async def test_selfrole_remove_unknown_role(e2e_bot, admin, guild):
    role = dpytest.backend.make_role("Nothing", guild, permissions=0)
    await say(f"!selfrole remove <@&{role.id}>", admin)
    assert last_embed().title
