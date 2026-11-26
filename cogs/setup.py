"""Server setup wizard and settings dashboard commands."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from core.embeds import error_embed, info_embed, success_embed, warning_embed
from services.settings_transfer import (
    MAX_IMPORT_BYTES,
    SettingsImportError,
    apply_plan,
    export_settings,
    parse_settings,
    plan_import,
)
from views.confirm import ConfirmView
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

    @commands.hybrid_group(
        name="settings",
        aliases=["config"],
        description="Configure this server: dashboard, export and import",
        fallback="dashboard",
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

    @settings.command(
        name="export",
        description="Download this server's configuration as a JSON file",
    )
    @commands.guild_only()
    @checks.admin_or_permissions(administrator=True)
    async def settings_export(self, ctx: GuildContext):
        """Send the server configuration as a JSON file (no cases, warnings or user data)."""
        payload = await export_settings(self.bot, ctx.guild)
        await ctx.send(
            embed=info_embed(
                title="Settings Export",
                description=(
                    "Your configuration is attached. Use `/settings import` with this file on "
                    "any server to apply it. Cases, warnings and reminders are not included."
                ),
            ),
            file=discord.File(io.BytesIO(payload), filename=f"tg9-settings-{ctx.guild.id}.json"),
            ephemeral=True,
        )

    @settings.command(
        name="import",
        description="Apply a configuration file created by /settings export",
    )
    @discord.app_commands.describe(file="A JSON file produced by /settings export")
    @commands.guild_only()
    @checks.admin_or_permissions(administrator=True)
    async def settings_import(self, ctx: GuildContext, file: discord.Attachment):
        """Preview and apply a settings export, replacing this server's current configuration."""
        if file.size > MAX_IMPORT_BYTES:
            await ctx.send(
                embed=error_embed(
                    title="File Too Large",
                    description=f"Settings files are limited to {MAX_IMPORT_BYTES // 1000} KB.",
                ),
                ephemeral=True,
            )
            return

        try:
            document = parse_settings(await file.read())
        except SettingsImportError as exc:
            await ctx.send(
                embed=error_embed(title="Import Failed", description=str(exc)), ephemeral=True
            )
            return

        plan = plan_import(ctx.guild, document)
        description = "\n".join(plan.summary_lines())
        if plan.skipped:
            description += "\n\n**Skipped:**\n" + "\n".join(
                f"• {note}" for note in plan.skipped[:10]
            )
        view = ConfirmView(
            ctx.author.id,
            confirm_label="Apply settings",
            confirm_style=discord.ButtonStyle.danger,
            timeout=120.0,
        )
        prompt = await ctx.send(
            embed=warning_embed(
                title="Replace server settings?",
                description=description[:4000]
                + "\n\nThis overwrites the current configuration, including warning presets "
                "and configured roles.",
            ),
            view=view,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await view.wait()
        if not view.value:
            await prompt.edit(
                embed=info_embed(title="Import Cancelled", description="Nothing was changed."),
                view=None,
            )
            return

        await apply_plan(self.bot, ctx.guild, plan)
        await prompt.edit(
            embed=success_embed(
                title="Settings Imported",
                description="The configuration has been applied.",
            ),
            view=None,
        )


async def setup(bot: Tg9Bot):
    await bot.add_cog(Setup(bot))
