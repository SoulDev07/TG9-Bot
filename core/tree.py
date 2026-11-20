"""Centralized application command tree and interaction error dispatcher."""

from __future__ import annotations

import discord
from discord import app_commands

from core.context import bot_from
from core.embeds import error_embed
from core.errors import handle_app_command_error
from core.logger import get_logger

logger = get_logger()


class BotCommandTree(app_commands.CommandTree):
    """Custom command tree providing global interaction guards and error dispatching."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Global guard for slash commands, modals, and component interactions."""
        if interaction.user.bot:
            return False

        if await bot_from(interaction).blacklist_repo.is_blacklisted(interaction.user.id):
            embed = error_embed(
                title="Access Denied",
                description="You are globally blacklisted from interacting with this bot.",
            )
            if not interaction.response.is_done():
                await interaction.response.send_message(embed=embed, ephemeral=True)
            return False

        return True

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        """Centralized application command error handler for slash commands."""
        await handle_app_command_error(interaction, error)
