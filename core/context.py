"""Typed command contexts so cogs can rely on guild-only attributes without Optional noise."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import discord
from discord.ext import commands

if TYPE_CHECKING:
    from bot import Tg9Bot


class BotContext(commands.Context["Tg9Bot"]):
    """Command context bound to :class:`bot.Tg9Bot` (guild or DM)."""


class GuildContext(BotContext):
    """Command context for ``@commands.guild_only()`` commands.

    The runtime object is a plain ``commands.Context``; this class only narrows the static types.
    """

    guild: discord.Guild
    author: discord.Member
    me: discord.Member
    channel: discord.TextChannel | discord.VoiceChannel | discord.StageChannel | discord.Thread


def bot_from(interaction: discord.Interaction) -> Tg9Bot:
    """Return the running bot for an interaction (``interaction.client`` is typed as Client)."""
    return cast("Tg9Bot", interaction.client)
