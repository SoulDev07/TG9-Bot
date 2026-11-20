"""Server setup wizard and settings dashboard commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from views.settings import SettingsDashboardView
from views.setup import SetupWizardView

if TYPE_CHECKING:
    from bot import Tg9Bot


class Setup(commands.Cog, name="setup"):
    """Server Configuration & Interactive UI Setup"""

    def __init__(self, bot: Tg9Bot):
        self.bot = bot

    @commands.hybrid_command(
        name="setup",
        description="Launch the interactive server onboarding setup wizard",
    )
    @discord.app_commands.default_permissions(administrator=True)
    @commands.guild_only()
    @checks.admin_or_permissions(administrator=True)
    async def setup(self, ctx: GuildContext):
        """Launch the interactive setup wizard with channel and role pickers."""
        settings = await self.bot.guild_repo.get_or_create(
            ctx.guild.id,
            default_prefix=self.bot.config.prefix,
        )
        admin_roles = await self.bot.guild_repo.get_roles(ctx.guild.id, "admin")
        mod_roles = await self.bot.guild_repo.get_roles(ctx.guild.id, "mod")

        view = SetupWizardView(
            bot=self.bot,
            guild=ctx.guild,
            invoker_id=ctx.author.id,
            initial_settings=settings,
            initial_admin_roles=admin_roles,
            initial_mod_roles=mod_roles,
        )
        embed = view.build_embed()
        msg = await ctx.send(embed=embed, view=view, ephemeral=True)
        view.message = msg

    @commands.hybrid_command(
        name="settings",
        aliases=["config"],
        description="Open the interactive server configuration and module dashboard",
    )
    @discord.app_commands.default_permissions(administrator=True)
    @commands.guild_only()
    @checks.admin_or_permissions(administrator=True)
    async def settings(self, ctx: GuildContext):
        """Open the interactive settings dashboard with dynamic module toggle buttons."""
        view = SettingsDashboardView(
            bot=self.bot,
            guild=ctx.guild,
            invoker_id=ctx.author.id,
        )
        await view.initialize()
        embed = await view.build_embed()
        msg = await ctx.send(embed=embed, view=view, ephemeral=True)
        view.message = msg


async def setup(bot: Tg9Bot):
    await bot.add_cog(Setup(bot))
