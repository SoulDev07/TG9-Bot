"""Help command for Tg9 Bot."""

from __future__ import annotations

from typing import TYPE_CHECKING

from discord.ext import commands

from core.context import BotContext
from views.help import HelpMenuView

if TYPE_CHECKING:
    from bot import Tg9Bot


class Help(commands.Cog, name="help"):
    """Help Commands"""

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    @commands.hybrid_command(
        name="help",
        aliases=["commands", "cmds"],
        description="Browse command categories and syntax with an interactive dropdown",
    )
    async def help(self, ctx: BotContext) -> None:
        """Browse commands across all categories with an interactive menu."""
        view = HelpMenuView(bot=self.bot, invoker_id=ctx.author.id)
        embed = view.build_home_embed()
        message = await ctx.send(embed=embed, view=view)
        view.message = message


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Help(bot))
