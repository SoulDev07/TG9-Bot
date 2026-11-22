"""Interactive server settings dashboard with module toggle buttons built from the registry."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import discord

from core.embeds import make_embed
from core.modules import MODULES, ModuleSpec
from views.utils import disable_items

if TYPE_CHECKING:
    from bot import Tg9Bot

BUTTONS_PER_ROW = 4


class ModuleToggleButton(discord.ui.Button["SettingsDashboardView"]):
    """Button showing and flipping one module's enabled state."""

    def __init__(self, spec: ModuleSpec, enabled: bool, row: int) -> None:
        super().__init__(
            label=f"{spec.label}: {'ON' if enabled else 'OFF'}",
            style=discord.ButtonStyle.success if enabled else discord.ButtonStyle.danger,
            emoji=spec.emoji,
            custom_id=f"toggle_{spec.name}",
            row=row,
        )
        self.module_name = spec.name

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.toggle_module(interaction, self.module_name)


class RefreshButton(discord.ui.Button["SettingsDashboardView"]):
    """Button that reloads the dashboard from the database."""

    def __init__(self, row: int) -> None:
        super().__init__(
            label="Refresh",
            style=discord.ButtonStyle.secondary,
            emoji="🔄",
            custom_id="refresh_settings",
            row=row,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.refresh(interaction)


class SettingsDashboardView(discord.ui.View):
    """Dashboard view displaying guild config and one toggle button per registered module."""

    def __init__(
        self,
        bot: Tg9Bot,
        guild: discord.Guild,
        invoker_id: int,
    ) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.guild = guild
        self.invoker_id = invoker_id
        self._module_states: dict[str, bool] = {}
        self.message: discord.Message | None = None

    async def initialize(self) -> None:
        """Fetch current module states from the database and sync button visuals."""
        self._module_states = await self.bot.guild_repo.get_module_states(self.guild.id)
        self._update_button_visuals()

    def _update_button_visuals(self) -> None:
        """Rebuild buttons so styles and labels reflect the current module states."""
        self.clear_items()

        for index, spec in enumerate(MODULES.values()):
            enabled = self._module_states.get(spec.name, spec.default_enabled)
            self.add_item(ModuleToggleButton(spec, enabled, row=index // BUTTONS_PER_ROW))
        self.add_item(RefreshButton(row=(len(MODULES) - 1) // BUTTONS_PER_ROW + 1))

    async def toggle_module(self, interaction: discord.Interaction, module_name: str) -> None:
        """Flip one module and redraw the dashboard."""
        new_state = not self._module_states.get(module_name, True)
        await self.bot.guild_repo.set_module_enabled(self.guild.id, module_name, new_state)
        self._module_states[module_name] = new_state
        self._update_button_visuals()

        embed = await self.build_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    async def refresh(self, interaction: discord.Interaction) -> None:
        """Reload guild settings and update dashboard visuals."""
        await self.initialize()
        embed = await self.build_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    def _role_mentions(self, role_ids: set[int]) -> str:
        roles = (self.guild.get_role(rid) for rid in role_ids)
        mentions = [role.mention for role in roles if role is not None]
        return ", ".join(mentions) if mentions else "None configured"

    async def build_embed(self) -> discord.Embed:
        """Construct the dashboard status embed summarizing settings and module health."""
        settings = await self.bot.guild_repo.get(self.guild.id)
        roles = await self.bot.guild_repo.get_all_roles(self.guild.id)

        prefix = settings.prefix if settings else self.bot.config.prefix
        modlog_channel = (
            self.guild.get_channel(settings.modlog_channel_id)
            if settings and settings.modlog_channel_id
            else None
        )
        welcome_channel = (
            self.guild.get_channel(settings.welcome_channel_id)
            if settings and settings.welcome_channel_id
            else None
        )

        module_lines = [
            f"{spec.emoji} **{spec.label}**: "
            f"{'🟢 Enabled' if self._module_states.get(spec.name, spec.default_enabled) else '🔴 Disabled'}"
            f"\n-# {spec.description}"
            for spec in MODULES.values()
        ]

        return make_embed(
            title=f"Server Settings Dashboard: {self.guild.name}",
            description=(
                "Manage server configuration and toggle modules in real-time.\n"
                "Click the buttons below to enable or disable specific features."
            ),
            fields=[
                ("Command Prefix", f"`{prefix}`", True),
                ("ModLog Channel", modlog_channel.mention if modlog_channel else "None", True),
                (
                    "Welcome Channel",
                    welcome_channel.mention if welcome_channel else "None",
                    True,
                ),
                ("Administrator Roles", self._role_mentions(roles.get("admin", set())), False),
                ("Moderator Roles", self._role_mentions(roles.get("mod", set())), False),
                ("Feature Modules", "\n".join(module_lines), False),
            ],
            footer="Tg9 Settings Dashboard • Click toggle buttons to change module states",
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """Ensure only the administrator who opened the dashboard can use it."""
        if interaction.user.id != self.invoker_id:
            await interaction.response.send_message(
                "You cannot interact with another administrator's settings dashboard.",
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self) -> None:
        """Disable all dashboard buttons when timeout expires."""
        disable_items(self)
        if self.message:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)
