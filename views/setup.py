"""Interactive server setup wizard UI components using discord.ui."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from core.db.models import RoleType
from core.embeds import make_embed, success_embed
from views.base import BaseView
from views.utils import disable_items

if TYPE_CHECKING:
    from bot import Tg9Bot
    from core.db.models import GuildSettings


class SetupWizardView(BaseView):
    """Interactive onboarding wizard configuring channels and roles with live preview."""

    denied_message = "You cannot interact with another administrator's setup wizard."

    def __init__(
        self,
        bot: Tg9Bot,
        guild: discord.Guild,
        invoker_id: int,
        initial_settings: GuildSettings,
        initial_admin_roles: set[int],
        initial_mod_roles: set[int],
    ) -> None:
        super().__init__(invoker_id=invoker_id, timeout=300.0)
        self.bot = bot
        self.guild = guild

        self.selected_modlog_id: int | None = initial_settings.modlog_channel_id
        self.selected_welcome_id: int | None = initial_settings.welcome_channel_id
        self.selected_admin_role_id: int | None = next(iter(initial_admin_roles), None)
        self.selected_mod_role_id: int | None = next(iter(initial_mod_roles), None)

    def build_embed(self) -> discord.Embed:
        """Construct the live preview embed reflecting current draft selections."""
        modlog_channel = (
            self.guild.get_channel(self.selected_modlog_id) if self.selected_modlog_id else None
        )
        welcome_channel = (
            self.guild.get_channel(self.selected_welcome_id) if self.selected_welcome_id else None
        )
        admin_role = (
            self.guild.get_role(self.selected_admin_role_id)
            if self.selected_admin_role_id
            else None
        )
        mod_role = (
            self.guild.get_role(self.selected_mod_role_id) if self.selected_mod_role_id else None
        )

        modlog_display = modlog_channel.mention if modlog_channel else "*Not configured*"
        welcome_display = welcome_channel.mention if welcome_channel else "*Not configured*"
        admin_display = admin_role.mention if admin_role else "*Not configured*"
        mod_display = mod_role.mention if mod_role else "*Not configured*"

        return make_embed(
            title=f"Server Setup Wizard: {self.guild.name}",
            description=(
                "Configure your server's key channels and authority roles below.\n"
                "Selections update the preview in real-time. Click **Save & Apply** when finished."
            ),
            fields=[
                ("📁 ModLog Channel", modlog_display, True),
                ("👋 Welcome Channel", welcome_display, True),
                ("🛡️ Administrator Role", admin_display, True),
                ("⚔️ Moderator Role", mod_display, True),
            ],
            footer="Tg9 Setup Wizard • Changes will not apply until you click Save & Apply",
        )

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text, discord.ChannelType.news],
        placeholder="Select ModLog audit channel...",
        min_values=1,
        max_values=1,
        row=0,
    )
    async def select_modlog(
        self,
        interaction: discord.Interaction,
        select: discord.ui.ChannelSelect,
    ) -> None:
        """Handle selection of the ModLog audit channel."""
        self.selected_modlog_id = select.values[0].id
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text, discord.ChannelType.news],
        placeholder="Select Welcome announcements channel...",
        min_values=1,
        max_values=1,
        row=1,
    )
    async def select_welcome(
        self,
        interaction: discord.Interaction,
        select: discord.ui.ChannelSelect,
    ) -> None:
        """Handle selection of the Welcome announcements channel."""
        self.selected_welcome_id = select.values[0].id
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Select Administrator role...",
        min_values=1,
        max_values=1,
        row=2,
    )
    async def select_admin_role(
        self,
        interaction: discord.Interaction,
        select: discord.ui.RoleSelect,
    ) -> None:
        """Handle selection of the designated Administrator role."""
        self.selected_admin_role_id = select.values[0].id
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.select(
        cls=discord.ui.RoleSelect,
        placeholder="Select Moderator role...",
        min_values=1,
        max_values=1,
        row=3,
    )
    async def select_mod_role(
        self,
        interaction: discord.Interaction,
        select: discord.ui.RoleSelect,
    ) -> None:
        """Handle selection of the designated Moderator role."""
        self.selected_mod_role_id = select.values[0].id
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(
        label="Save & Apply",
        style=discord.ButtonStyle.success,
        emoji="💾",
        row=4,
    )
    async def save_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        """Persist draft configuration changes to SQLite database."""
        guild_id = self.guild.id

        if self.selected_modlog_id is not None:
            await self.bot.guild_repo.set_modlog_channel(guild_id, self.selected_modlog_id)

        if self.selected_welcome_id is not None:
            await self.bot.guild_repo.set_welcome_channel(guild_id, self.selected_welcome_id)

        if self.selected_admin_role_id is not None:
            await self.bot.guild_repo.add_role(
                guild_id, self.selected_admin_role_id, RoleType.ADMIN
            )

        if self.selected_mod_role_id is not None:
            await self.bot.guild_repo.add_role(guild_id, self.selected_mod_role_id, RoleType.MOD)

        disable_items(self)

        confirmation_embed = success_embed(
            title="Configuration Saved!",
            description=(
                f"Successfully updated configuration for **{self.guild.name}**!\n"
                "You can inspect or adjust module toggles anytime using `/settings`."
            ),
        )
        await interaction.response.edit_message(embed=confirmation_embed, view=self)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, row=4)
    async def cancel_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        """Cancel wizard session without applying draft changes."""
        disable_items(self)

        cancel_embed = make_embed(
            title="Setup Cancelled",
            description="Wizard session was cancelled. No configuration changes were saved.",
            color=0x808080,
        )
        await interaction.response.edit_message(embed=cancel_embed, view=self)
        self.stop()
