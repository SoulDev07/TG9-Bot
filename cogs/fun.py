"""Fun and mini-game commands cog."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core.context import BotContext
from core.embeds import EmbedColor, make_embed
from core.modules import ModuleCog
from views.games import RockPaperScissorsView

if TYPE_CHECKING:
    from bot import Tg9Bot

EMBED_COLORS = {
    "default": EmbedColor.WARNING,
    "win": EmbedColor.SUCCESS,
    "draw": EmbedColor.WARNING,
    "lose": EmbedColor.ERROR,
}


class Fun(ModuleCog, name="fun"):
    """Fun Commands"""

    module_name = "fun"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    def get_embed(
        self,
        ctx: BotContext,
        title: str,
        desc: str = "",
        color: int = EmbedColor.WARNING,
    ) -> discord.Embed:
        return make_embed(
            title=title,
            description=desc,
            color=color,
            author_name=ctx.author.display_name,
            author_icon=ctx.author.display_avatar.url,
        )

    @commands.hybrid_command(
        name="coinflip",
        aliases=["flip", "coin"],
        description="Flip a coin",
    )
    async def coinflip(self, ctx: BotContext) -> None:
        """Flip a coin"""
        result = random.choice(["Heads", "Tails"])
        result_embed = self.get_embed(
            ctx,
            title="Coinflip",
            desc=f"The coin landed on: **{result}**",
            color=EMBED_COLORS["default"],
        )
        await ctx.send(embed=result_embed)

    @commands.hybrid_command(
        name="rps",
        aliases=["rockpaperscissors"],
        description="Play interactive Rock, Paper, Scissors with buttons",
    )
    async def rock_paper_scissors(self, ctx: BotContext) -> None:
        """Play interactive Rock, Paper, Scissors with buttons."""
        view = RockPaperScissorsView(invoker=ctx.author)
        embed = self.get_embed(
            ctx,
            title="Rock, Paper, Scissors!",
            desc="Choose your move below by clicking a button:",
            color=EMBED_COLORS["default"],
        )
        message = await ctx.send(embed=embed, view=view)
        view.message = message

    @commands.hybrid_command(
        name="roll",
        aliases=["dice"],
        description="Roll dice with configurable sides and count",
    )
    @discord.app_commands.describe(
        sides="Number of sides per die (default: 6, max: 1000)",
        count="Number of dice to roll (default: 1, max: 20)",
    )
    async def roll(
        self,
        ctx: BotContext,
        sides: commands.Range[int, 2, 1000] = 6,
        count: commands.Range[int, 1, 20] = 1,
    ) -> None:
        """Roll dice with configurable sides and count."""
        rolls = [random.randint(1, sides) for _ in range(count)]
        total = sum(rolls)

        if count == 1:
            desc = f"🎲 You rolled a **{rolls[0]}** (1d{sides})!"
        else:
            rolls_str = ", ".join(str(r) for r in rolls)
            desc = f"🎲 Rolls: `{rolls_str}`\n**Total:** **{total}** ({count}d{sides})"

        embed = self.get_embed(ctx, title="Dice Roll", desc=desc, color=EMBED_COLORS["default"])
        await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="8ball",
        aliases=["eightball", "ball"],
        description="Ask the magic 8-ball a question",
    )
    @discord.app_commands.describe(question="The question to ask the magic 8-ball")
    async def eight_ball(self, ctx: BotContext, *, question: str) -> None:
        """Ask the magic 8-ball a question."""
        answers = [
            "It is certain.",
            "It is decidedly so.",
            "Without a doubt.",
            "Yes definitely.",
            "You may rely on it.",
            "As I see it, yes.",
            "Most likely.",
            "Outlook good.",
            "Yes.",
            "Signs point to yes.",
            "Reply hazy, try again.",
            "Ask again later.",
            "Better not tell you now.",
            "Cannot predict now.",
            "Concentrate and ask again.",
            "Don't count on it.",
            "My reply is no.",
            "My sources say no.",
            "Outlook not so good.",
            "Very doubtful.",
        ]
        answer = random.choice(answers)
        embed = self.get_embed(
            ctx,
            title="🎱 Magic 8-Ball",
            desc=f"**Question:** {question}\n**Answer:** {answer}",
            color=EMBED_COLORS["default"],
        )
        await ctx.send(embed=embed)


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Fun(bot))
