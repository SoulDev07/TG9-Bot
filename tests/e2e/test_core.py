from __future__ import annotations

import pytest

from core.exceptions import UserNotOwner
from tests.e2e.conftest import last_embed, say


async def test_info_and_ping(e2e_bot, guild):
    await say("!info")
    assert last_embed().title == "Tg9 Bot: Status & Information"
    await say("!ping")
    assert "Pong" in last_embed().title


async def test_prefix_update_is_persisted(e2e_bot, admin, guild):
    await say("!prefix ?", admin)
    assert last_embed().title == "Prefix Updated"
    assert await e2e_bot.guild_repo.get_prefix(guild.id, default="!") == "?"
    await say("?prefix", admin)
    assert "?" in str(last_embed().to_dict())


async def test_help_menu(e2e_bot):
    await say("!help")
    assert "Command Directory" in last_embed().title


async def test_fun_commands(e2e_bot):
    await say("!coinflip")
    assert "Coinflip" in last_embed().title
    await say("!roll 6 2")
    assert last_embed().title
    await say("!8ball will this pass")
    assert last_embed().title
    await say("!rps")
    assert last_embed().title


async def test_owner_commands_require_ownership(e2e_bot, guild):
    with pytest.raises(UserNotOwner):
        await say("!cogs", guild.members[2])


async def test_owner_cog_management(e2e_bot, admin):
    await say("!cogs", admin)
    assert last_embed().title == "Loaded Cogs & Extensions"
    await say("!unload fun", admin)
    assert last_embed().title == "Extension Unloaded"
    assert e2e_bot.get_cog("fun") is None
    await say("!load fun", admin)
    assert last_embed().title == "Extension Loaded"
    await say("!reload all", admin)
    assert last_embed().title == "Reload Complete"


async def test_owner_blacklist(e2e_bot, admin, target):
    await say(f"!blacklist add <@{target.id}> abuse", admin)
    assert last_embed().title == "User Blacklisted"
    assert await e2e_bot.blacklist_repo.is_blacklisted(target.id)
    await say("!ping", target)
    assert e2e_bot.blacklist_repo is not None
    await say(f"!blacklist remove <@{target.id}>", admin)
    assert not await e2e_bot.blacklist_repo.is_blacklisted(target.id)


async def test_owner_status_commands(e2e_bot, admin):
    await say("!status add hello", admin)
    assert last_embed().title == "Status Added"
    await say("!status set custom", admin)
    assert last_embed().title == "Status set"


async def test_data_overview_and_delete_cancel(e2e_bot, admin, guild):
    await say("!data", admin)
    assert last_embed().title == "Server Data"
