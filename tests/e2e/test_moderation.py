from __future__ import annotations

import discord.ext.test as dpytest
import pytest
from discord.ext import commands

from core.exceptions import HierarchyError, MissingRoleOrPermission, UserFacingError
from tests.e2e.conftest import last_embed, say


async def test_say_and_embed(e2e_bot, admin):
    await say("!say hello there", admin)
    assert dpytest.get_message().content == "hello there"
    await say("!embed shout", admin)
    assert dpytest.get_embed().description == "shout"


async def test_non_privileged_member_denied(e2e_bot, guild):
    plain = guild.members[2]
    with pytest.raises(MissingRoleOrPermission):
        await say("!say nope", plain)


async def test_timeout_and_untimeout_create_cases(e2e_bot, admin, target):
    await say(f"!timeout <@{target.id}> 10m spamming", admin)
    assert last_embed().title == "Member Timed Out"
    await say(f"!untimeout <@{target.id}>", admin)
    assert last_embed().title == "Timeout Revoked"
    cases = await e2e_bot.case_repo.get_cases_for_user(target.guild.id, target.id)
    assert len(cases) == 2


async def test_timeout_rejects_bad_durations(e2e_bot, admin, target):
    with pytest.raises(commands.BadArgument, match="Could not read"):
        await say(f"!timeout <@{target.id}> nonsense", admin)
    with pytest.raises(commands.BadArgument, match="28 days"):
        await say(f"!timeout <@{target.id}> 60d", admin)


async def test_kick_records_case(e2e_bot, admin, target):
    await say(f"!kick <@{target.id}> rude", admin)
    assert last_embed().title == "User Kicked!"
    cases = await e2e_bot.case_repo.get_cases_for_user(target.guild.id, target.id)
    assert [c.reason for c in cases] == ["rude"]


async def test_ban_records_case(e2e_bot, admin, target):
    await say(f"!ban <@{target.id}> raid", admin)
    assert last_embed().title == "User Banned!"
    assert await e2e_bot.case_repo.get_case(target.guild.id, 1) is not None


async def test_tempban_schedules_unban(e2e_bot, admin, target):
    guild_id, user_id = target.guild.id, target.id
    await say(f"!tempban <@{user_id}> 1h reason", admin)
    assert last_embed().title == "User Temporarily Banned"
    assert await e2e_bot.tempban_repo.get_tempban(guild_id, user_id) is not None


async def test_tempban_rejects_bad_duration(e2e_bot, admin, target):
    with pytest.raises(commands.BadArgument, match="Could not read"):
        await say(f"!tempban <@{target.id}> forever", admin)


async def test_softban_validates_days(e2e_bot, admin, target):
    with pytest.raises(commands.RangeError):
        await say(f"!softban <@{target.id}> 9 oops", admin)


async def test_cannot_moderate_bot_itself(e2e_bot, admin):
    with pytest.raises(HierarchyError, match="myself"):
        await say(f"!kick <@{e2e_bot.user.id}>", admin)


@pytest.mark.parametrize("command", ["unban abc", "hackban abc"])
async def test_non_numeric_ids_rejected(e2e_bot, admin, command):
    with pytest.raises(commands.BadArgument, match="valid Discord ID"):
        await say(f"!{command}", admin)


async def test_massban_without_valid_ids(e2e_bot, admin):
    with pytest.raises(commands.BadArgument, match="No valid numeric"):
        await say("!massban abc def", admin)


async def test_roles_configuration_roundtrip(e2e_bot, admin, guild):
    role = dpytest.backend.make_role("Helpers", guild, permissions=0)
    await say(f"!roles add mod <@&{role.id}>", admin)
    assert dpytest.get_embed().title == "Role Configured"
    assert await e2e_bot.guild_repo.get_roles(guild.id, "mod") == {role.id}

    await say("!roles list", admin)
    assert role.mention in str(dpytest.get_embed().to_dict())

    await say(f"!roles remove mod <@&{role.id}>", admin)
    assert dpytest.get_embed().title == "Role Removed"
    with pytest.raises(UserFacingError, match="not registered"):
        await say(f"!roles remove mod <@&{role.id}>", admin)
    with pytest.raises(commands.BadLiteralArgument):
        await say(f"!roles add bogus <@&{role.id}>", admin)


async def test_configured_mod_role_grants_access(e2e_bot, admin, guild):
    plain = guild.members[2]
    role = dpytest.backend.make_role("Mods", guild, permissions=0)
    await e2e_bot.guild_repo.add_role(guild.id, role.id, "mod")
    await dpytest.add_role(plain, role)
    await say("!say allowed", plain)
    assert dpytest.get_message().content == "allowed"


async def test_selfrole_management(e2e_bot, admin, guild):
    role = dpytest.backend.make_role("Gamer", guild, permissions=0)
    await say(f"!selfrole add <@&{role.id}>", admin)
    dpytest.get_embed()
    assert await e2e_bot.guild_repo.get_roles(guild.id, "selfrole") == {role.id}
    await say("!selfrole list", admin)
    assert role.mention in str(dpytest.get_embed().to_dict())
    await say(f"!selfrole remove <@&{role.id}>", admin)
    dpytest.get_embed()
    assert await e2e_bot.guild_repo.get_roles(guild.id, "selfrole") == set()
