"""Tests for welcome messages and allowed-mention policies."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from cogs.welcome import DEFAULT_WELCOME_MESSAGE, Welcome, render_welcome
from core.mentions import SAFE_MENTIONS, mentions_for
from tests.helpers import FakeGuild, make_member


class TestRender:
    def _member(self, guild: FakeGuild, name: str = "Alex") -> MagicMock:
        member = guild.add_member(make_member(77, position=1))
        member.display_name = name
        return member

    def test_all_variables_are_filled(self, guild) -> None:
        member = self._member(guild)
        text = render_welcome("{user}|{username}|{server}|{member_count}", member)
        assert text == "<@77>|Alex|Test Guild|10"

    def test_default_template_renders(self, guild) -> None:
        text = render_welcome(DEFAULT_WELCOME_MESSAGE, self._member(guild))
        assert "<@77>" in text
        assert "Test Guild" in text
        assert "{" not in text

    def test_variables_in_a_username_are_not_expanded(self, guild) -> None:
        member = self._member(guild, name="{server}")
        assert render_welcome("hi {username}", member) == "hi {server}"

    def test_unknown_placeholders_and_format_syntax_are_left_alone(self, guild) -> None:
        member = self._member(guild)
        assert render_welcome("{foo} {0} {user.__class__}", member) == "{foo} {0} {user.__class__}"


class TestListener:
    @staticmethod
    def _channel(guild: FakeGuild, *, can_send: bool = True) -> MagicMock:
        channel = MagicMock(spec=discord.TextChannel)
        channel.id = 88
        channel.send = AsyncMock()
        channel.permissions_for.return_value = SimpleNamespace(send_messages=can_send)
        guild.channels[88] = channel
        return channel

    async def _configure(self, bot, guild, message: str | None = None) -> None:
        await bot.guild_repo.get_or_create(guild.id)
        await bot.guild_repo.set_welcome_channel(guild.id, 88)
        if message:
            await bot.guild_repo.set_welcome_message(guild.id, message)

    async def test_greets_new_members_with_the_configured_template(self, bot, guild) -> None:
        channel = self._channel(guild)
        await self._configure(bot, guild, "Hello {user}!")
        member = guild.add_member(make_member(77))

        await Welcome(bot).on_member_join(member)  # type: ignore[arg-type]

        channel.send.assert_awaited_once()
        assert channel.send.await_args.args[0] == "Hello <@77>!"

    async def test_only_the_new_member_can_be_pinged(self, bot, guild) -> None:
        channel = self._channel(guild)
        await self._configure(bot, guild, "{user} @everyone")
        member = guild.add_member(make_member(77))

        await Welcome(bot).on_member_join(member)  # type: ignore[arg-type]

        mentions = channel.send.await_args.kwargs["allowed_mentions"]
        assert mentions.everyone is False
        assert mentions.roles is False
        assert mentions.users == [member]

    async def test_stays_quiet_when_nothing_is_configured(self, bot, guild) -> None:
        channel = self._channel(guild)
        member = guild.add_member(make_member(77))
        await Welcome(bot).on_member_join(member)  # type: ignore[arg-type]
        channel.send.assert_not_awaited()

    async def test_respects_the_module_toggle(self, bot, guild) -> None:
        channel = self._channel(guild)
        await self._configure(bot, guild)
        await bot.guild_repo.set_module_enabled(guild.id, "welcome", False)
        await Welcome(bot).on_member_join(guild.add_member(make_member(77)))  # type: ignore[arg-type]
        channel.send.assert_not_awaited()

    async def test_ignores_bots(self, bot, guild) -> None:
        channel = self._channel(guild)
        await self._configure(bot, guild)
        robot = guild.add_member(make_member(78))
        robot.bot = True
        await Welcome(bot).on_member_join(robot)  # type: ignore[arg-type]
        channel.send.assert_not_awaited()

    async def test_does_not_try_to_send_without_permission(self, bot, guild) -> None:
        channel = self._channel(guild, can_send=False)
        await self._configure(bot, guild)
        await Welcome(bot).on_member_join(guild.add_member(make_member(77)))  # type: ignore[arg-type]
        channel.send.assert_not_awaited()

    async def test_discord_errors_are_swallowed(self, bot, guild) -> None:
        channel = self._channel(guild)
        channel.send.side_effect = discord.HTTPException(MagicMock(status=500), "boom")
        await self._configure(bot, guild)
        await Welcome(bot).on_member_join(guild.add_member(make_member(77)))  # type: ignore[arg-type]


class TestMentions:
    def test_bot_default_never_allows_mass_pings(self) -> None:
        assert SAFE_MENTIONS.everyone is False
        assert SAFE_MENTIONS.roles is False
        assert SAFE_MENTIONS.users is True
        assert SAFE_MENTIONS.replied_user is False

    @pytest.mark.parametrize("can_ping", [True, False])
    def test_echoed_text_follows_the_invokers_own_permission(self, can_ping: bool) -> None:
        member = make_member(5)
        member.guild_permissions = discord.Permissions(mention_everyone=can_ping)
        mentions = mentions_for(member)
        assert mentions.everyone is can_ping
        assert mentions.roles is can_ping
        assert mentions.users is True
