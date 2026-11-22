from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
from discord import app_commands

from core.prefix import dynamic_prefix_resolver
from core.tree import BotCommandTree


def make_interaction(bot, user_id: int, *, is_bot: bool = False, done: bool = False) -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    interaction.client = bot
    interaction.user = SimpleNamespace(id=user_id, bot=is_bot)
    interaction.response = MagicMock()
    interaction.response.is_done.return_value = done
    interaction.response.send_message = AsyncMock()
    return interaction


async def test_prefix_falls_back_to_default_in_dms(bot):
    message = SimpleNamespace(guild=None)
    prefixes = await dynamic_prefix_resolver(bot, message)
    assert bot.config.prefix in prefixes


async def test_prefix_uses_guild_override(bot, guild):
    await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
    await bot.guild_repo.update_prefix(guild.id, "?")
    prefixes = await dynamic_prefix_resolver(bot, SimpleNamespace(guild=guild))
    assert "?" in prefixes
    assert "!" not in prefixes


async def test_tree_ignores_bot_users(bot):
    tree = BotCommandTree(discord.Client(intents=discord.Intents.none()))
    assert await tree.interaction_check(make_interaction(bot, 5, is_bot=True)) is False


async def test_tree_blocks_blacklisted_users(bot):
    tree = BotCommandTree(discord.Client(intents=discord.Intents.none()))
    await bot.blacklist_repo.add(999, "abuse", 1)
    interaction = make_interaction(bot, 999)
    assert await tree.interaction_check(interaction) is False
    interaction.response.send_message.assert_awaited_once()


async def test_tree_does_not_double_respond_to_blacklisted_users(bot):
    tree = BotCommandTree(discord.Client(intents=discord.Intents.none()))
    await bot.blacklist_repo.add(999, "abuse", 1)
    interaction = make_interaction(bot, 999, done=True)
    assert await tree.interaction_check(interaction) is False
    interaction.response.send_message.assert_not_awaited()


async def test_tree_allows_normal_users(bot):
    tree = BotCommandTree(discord.Client(intents=discord.Intents.none()))
    assert await tree.interaction_check(make_interaction(bot, 1234)) is True


async def test_tree_reports_command_errors_to_user(bot):
    tree = BotCommandTree(discord.Client(intents=discord.Intents.none()))
    interaction = make_interaction(bot, 1234)
    interaction.command = None
    await tree.on_error(interaction, app_commands.CheckFailure("nope"))
    interaction.response.send_message.assert_awaited()
