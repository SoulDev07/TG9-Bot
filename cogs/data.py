"""Data retention: self-service server data deletion and automatic cleanup after the bot leaves."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord
from discord.ext import commands, tasks

from core import checks
from core.context import GuildContext
from core.embeds import EmbedColor, info_embed, make_embed, success_embed
from core.errors import report_error
from core.logger import get_logger
from views.confirm import ConfirmView

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()


class Data(commands.Cog, name="data"):
    """Server Data Management"""

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.retention_worker.start()

    async def cog_unload(self) -> None:
        self.retention_worker.cancel()

    @tasks.loop(hours=24.0)
    async def retention_worker(self) -> None:
        """Delete data for servers the bot left more than ``data_retention_days`` ago."""
        try:
            await self.reconcile_departures()
            cutoff = datetime.now(UTC) - timedelta(days=self.bot.config.data_retention_days)
            for guild_id in await self.bot.guild_repo.get_guilds_left_before(cutoff):
                if self.bot.get_guild(guild_id) is not None:
                    await self.bot.guild_repo.mark_rejoined(guild_id)
                    continue
                await self.bot.purge_guild_data(guild_id)
        except Exception as exc:
            report_error(exc, source="task", command="retention_worker")

    @retention_worker.before_loop
    async def before_retention_worker(self) -> None:
        await self.bot.wait_until_ready()

    async def reconcile_departures(self) -> None:
        """Catch guilds the bot left (or rejoined) while it was offline."""
        for guild_id in await self.bot.guild_repo.get_all_guild_ids():
            if self.bot.get_guild(guild_id) is None:
                await self.bot.guild_repo.mark_left(guild_id)
            else:
                await self.bot.guild_repo.mark_rejoined(guild_id)

    @commands.hybrid_group(
        name="data",
        description="Information and controls for the data stored about this server",
    )
    @discord.app_commands.default_permissions(administrator=True)
    @commands.guild_only()
    @checks.guildowner()
    async def data(self, ctx: GuildContext) -> None:
        """Explain what is stored and how to delete it."""
        if ctx.invoked_subcommand is not None:
            return
        await ctx.send(
            embed=info_embed(
                title="Server Data",
                description=(
                    "Tg9 stores this server's settings, roles, moderation cases, warnings, "
                    "scheduled unbans and reminders. Message content is never stored.\n\n"
                    "• `/data delete` permanently erases all of it right now.\n"
                    f"• If the bot leaves, its data is deleted automatically after "
                    f"{self.bot.config.data_retention_days} days."
                ),
            )
        )

    @data.command(name="delete", description="Permanently delete all data stored for this server")
    @commands.guild_only()
    @checks.guildowner()
    async def data_delete(self, ctx: GuildContext) -> None:
        """Erase every record stored for this server after confirmation."""
        view = ConfirmView(invoker_id=ctx.author.id, confirm_label="Delete all server data")
        prompt = await ctx.send(
            embed=make_embed(
                title="⚠️ Delete all server data?",
                description=(
                    "This permanently erases settings, configured roles, moderation cases, "
                    "warnings, scheduled unbans and reminders for this server.\n"
                    "**This cannot be undone.** Active bans and timeouts on Discord are not lifted."
                ),
                color=EmbedColor.WARNING,
            ),
            view=view,
        )
        await view.wait()

        if not view.value:
            await prompt.edit(
                embed=info_embed(title="Cancelled", description="No data was deleted."),
                view=None,
            )
            return

        await self.bot.purge_guild_data(ctx.guild.id)
        await prompt.edit(
            embed=success_embed(
                title="Server data deleted",
                description="Everything stored for this server has been erased. "
                "Default settings are restored the next time they're needed.",
            ),
            view=None,
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Data(bot))
