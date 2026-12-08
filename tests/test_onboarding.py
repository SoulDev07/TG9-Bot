"""Tests for the first-join onboarding welcome card and persistent buttons."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from bot import Tg9Bot
from core.config import BotConfig
from views.help import HelpMenuView
from views.onboarding import GuildOnboardingView
from views.setup import SetupWizardView


def _make_system_channel(*, send: bool = True, embed: bool = True) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 777
    channel.permissions_for.return_value = SimpleNamespace(
        send_messages=send,
        embed_links=embed,
    )
    channel.send = AsyncMock()
    return channel


async def test_on_guild_join_posts_onboarding_card_to_system_channel(tmp_path: Path) -> None:
    async with Tg9Bot(BotConfig(database_path=str(tmp_path / "bot.db"), owners=set())) as bot:
        await bot.db.initialize()
        channel = _make_system_channel(send=True, embed=True)
        guild = MagicMock(spec=discord.Guild)
        guild.id = 12345
        guild.name = "New Guild"
        guild.member_count = 5
        guild.me = MagicMock(spec=discord.Member)
        guild.system_channel = channel

        await bot.on_guild_join(guild)

        channel.send.assert_awaited_once()
        kwargs = channel.send.call_args.kwargs
        assert "New Guild" in kwargs["embed"].title
        assert isinstance(kwargs["view"], GuildOnboardingView)


async def test_on_guild_join_skips_when_system_channel_unwritable(tmp_path: Path) -> None:
    async with Tg9Bot(BotConfig(database_path=str(tmp_path / "bot.db"), owners=set())) as bot:
        await bot.db.initialize()
        channel = _make_system_channel(send=False, embed=True)
        guild = MagicMock(spec=discord.Guild)
        guild.id = 12346
        guild.name = "Locked Guild"
        guild.member_count = 5
        guild.me = MagicMock(spec=discord.Member)
        guild.system_channel = channel

        await bot.on_guild_join(guild)
        channel.send.assert_not_awaited()


async def test_onboarding_launch_setup_requires_admin(bot) -> None:
    view = GuildOnboardingView()
    guild = MagicMock(spec=discord.Guild)
    guild.id = 2000
    guild.name = "Test"
    guild.get_channel = lambda _: None
    guild.get_role = lambda _: None

    member = MagicMock(spec=discord.Member)
    member.id = 99
    member.guild = guild
    member.roles = []
    member.guild_permissions = discord.Permissions.none()

    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild = guild
    interaction.user = member
    interaction.client = bot
    interaction.response = MagicMock()
    interaction.response.send_message = AsyncMock()

    await view.launch_setup_button.callback(interaction)
    assert interaction.response.send_message.await_count == 1
    assert interaction.response.send_message.call_args.kwargs["ephemeral"] is True
    assert (
        "Administrator Required"
        in interaction.response.send_message.call_args.kwargs["embed"].title
    )

    # Now grant administrator and verify SetupWizardView is opened
    member.guild_permissions = discord.Permissions(administrator=True)
    await view.launch_setup_button.callback(interaction)
    assert isinstance(interaction.response.send_message.call_args.kwargs["view"], SetupWizardView)


async def test_onboarding_view_help_opens_help_menu(bot) -> None:
    bot.user.name = "Tg9"
    bot.user.display_avatar = SimpleNamespace(url="https://example.com/avatar.png")
    view = GuildOnboardingView()
    user = MagicMock(spec=discord.User)
    user.id = 55

    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = user
    interaction.client = bot
    interaction.response = MagicMock()
    interaction.response.send_message = AsyncMock()

    await view.view_help_button.callback(interaction)
    interaction.response.send_message.assert_awaited_once()
    kwargs = interaction.response.send_message.call_args.kwargs
    assert kwargs["ephemeral"] is True
    assert isinstance(kwargs["view"], HelpMenuView)
