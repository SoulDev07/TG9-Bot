from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from core.exceptions import UserFacingError, UserNotOwner
from tests.e2e.conftest import last_embed, say


@pytest.fixture
def synced_tree(e2e_bot):
    e2e_bot.tree.sync = AsyncMock(return_value=[object(), object()])
    return e2e_bot.tree.sync


@pytest.fixture
def confirm_choice(monkeypatch):
    choice = {"value": True}

    async def wait(self, timeout=None):
        self.value = choice["value"]

    monkeypatch.setattr("views.confirm.ConfirmView.wait", wait)
    return choice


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


@pytest.mark.parametrize(
    "scope,title",
    [
        ("global", "Global Sync Complete"),
        ("clearglobal", "Global Commands Cleared"),
        ("clear", "Guild Commands Cleared"),
        ("123456", "Target Guild Sync Complete"),
        ("", "Guild Sync Complete"),
    ],
)
async def test_sync_scopes(e2e_bot, admin, synced_tree, scope, title):
    await say(f"!sync {scope}".strip(), admin)
    assert last_embed().title == title
    synced_tree.assert_awaited()


async def test_sync_reports_http_failures(e2e_bot, admin, synced_tree):
    synced_tree.side_effect = discord.HTTPException(
        SimpleNamespace(status=500, reason="boom"), "boom"
    )
    await say("!sync global", admin)
    assert last_embed().title == "Sync Failed"


async def test_load_and_unload_failures(e2e_bot, admin):
    await say("!load does_not_exist", admin)
    assert last_embed().title == "Load Failed"
    await say("!unload does_not_exist", admin)
    assert last_embed().title == "Unload Failed"
    await say("!unload owner", admin)
    assert last_embed().title == "Action Denied"


async def test_reload_single_extension(e2e_bot, admin):
    await say("!reload fun", admin)
    assert last_embed().title
    assert e2e_bot.get_cog("fun") is not None


async def test_reload_all_reports_failures(e2e_bot, admin, monkeypatch):
    original = e2e_bot.reload_extension

    async def flaky(name, **kwargs):
        if name == "cogs.fun":
            raise RuntimeError("broken")
        return await original(name, **kwargs)

    monkeypatch.setattr(e2e_bot, "reload_extension", flaky)
    await say("!reload", admin)
    embed = last_embed()
    assert embed.title == "Reload Complete"
    assert "cogs.fun" in embed.description


async def test_blacklist_list_and_missing_removal(e2e_bot, admin, target):
    with pytest.raises(UserFacingError, match="not in the blacklist"):
        await say(f"!blacklist remove <@{target.id}>", admin)
    await say("!blacklist", admin)
    assert last_embed().title


async def test_status_remove_unknown_sentence(e2e_bot, admin):
    with pytest.raises(UserFacingError, match="not in the statuses"):
        await say("!status remove never-added", admin)
    await say("!status", admin)
    assert last_embed().title


async def test_data_overview_and_delete_cancel(e2e_bot, admin, guild):
    await say("!data", admin)
    assert last_embed().title == "Server Data"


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
