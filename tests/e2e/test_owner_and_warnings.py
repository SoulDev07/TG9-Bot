from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from cogs.warnings import warning_reason_autocomplete
from core.exceptions import UserFacingError
from tests.e2e.conftest import last_embed, say


@pytest.fixture
def synced_tree(e2e_bot):
    e2e_bot.tree.sync = AsyncMock(return_value=[object(), object()])
    return e2e_bot.tree.sync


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


async def test_warn_with_threshold_escalation(e2e_bot, admin, target):
    guild_id, user_id = target.guild.id, target.id
    await e2e_bot.warning_repo.set_action(guild_id, 2, "kick")
    await say(f"!warn <@{user_id}> 2 repeated spam", admin)
    embed = last_embed()
    assert embed.title == "User Warned!"
    assert "Automated Escalation" in str(embed.to_dict())
    actions = [c.action for c in await e2e_bot.case_repo.get_cases_for_user(guild_id, user_id)]
    assert "kick" in actions


async def test_warn_without_points_uses_default(e2e_bot, admin, target):
    await say(f"!warn <@{target.id}> being rude", admin)
    assert "+1" in str(last_embed().to_dict())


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


async def test_warnings_for_clean_member(e2e_bot, admin, target):
    await say(f"!warnings user <@{target.id}>", admin)
    assert "no recorded warnings" in last_embed().description


async def test_warnings_group_overview(e2e_bot, admin):
    await say("!warnings", admin)
    assert last_embed().title == "Warning Management"


async def test_reason_autocomplete_filters_by_text(e2e_bot, guild):
    interaction = SimpleNamespace(guild=guild, client=e2e_bot)
    choices = await warning_reason_autocomplete(interaction, "spam")
    assert choices and all("spam" in c.value for c in choices)
    assert await warning_reason_autocomplete(SimpleNamespace(guild=None, client=e2e_bot), "") == []
