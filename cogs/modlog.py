"""Forwards moderation events to the guild's modlog channel."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from services.modlog import Person

if TYPE_CHECKING:
    from bot import Tg9Bot
    from core.db.models import ModCase


class Modlog(commands.Cog, name="modlog"):
    """Listens for case events and posts them as modlog cards."""

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_tg9_case(
        self, guild: discord.Guild, case: ModCase, target: Person, moderator: Person
    ) -> None:
        await self.bot.modlog.post_case(guild, case, target, moderator)

    @commands.Cog.listener()
    async def on_tg9_modlog_embed(self, guild: discord.Guild, embed: discord.Embed) -> None:
        await self.bot.modlog.post_embed(guild, embed)


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Modlog(bot))
