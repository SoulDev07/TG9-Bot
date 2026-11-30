"""Reusable interactive confirmation view for high-impact actions."""

from __future__ import annotations

import discord

from views.base import BaseView
from views.utils import disable_items


class ConfirmView(BaseView):
    """Interactive confirmation dialog with Confirm and Cancel action buttons."""

    denied_message = "You cannot interact with another moderator's confirmation prompt."

    def __init__(
        self,
        invoker_id: int,
        confirm_label: str = "Confirm",
        cancel_label: str = "Cancel",
        confirm_style: discord.ButtonStyle = discord.ButtonStyle.danger,
        timeout: float = 60.0,
    ) -> None:
        super().__init__(invoker_id=invoker_id, timeout=timeout)
        self.value: bool | None = None

        self.confirm_button.label = confirm_label
        self.confirm_button.style = confirm_style
        self.cancel_button.label = cancel_label

    @discord.ui.button(style=discord.ButtonStyle.danger, emoji="⚠️", row=0)
    async def confirm_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        """Handle confirmation."""
        self.value = True
        disable_items(self)
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(style=discord.ButtonStyle.secondary, row=0)
    async def cancel_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        """Handle cancellation."""
        self.value = False
        disable_items(self)
        await interaction.response.edit_message(view=self)
        self.stop()

    async def on_timeout(self) -> None:
        """Treat a timeout as a cancellation and disable the buttons."""
        self.value = False
        await super().on_timeout()
