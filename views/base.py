"""Base view shared by every interactive view in the bot.

Centralizes the three things each view used to hand-roll: restricting use to one member, disabling
controls when the view times out, and reporting errors raised inside callbacks.
"""

from __future__ import annotations

import contextlib
from typing import Any

import discord
from discord.ui import Item

from core.errors import handle_app_command_error
from views.utils import disable_items


class BaseView(discord.ui.View):
    """A view that only ``invoker_id`` may use (any member when ``None``).

    Subclasses that post a message should store it in ``self.message`` so the controls can be
    disabled when the view times out. Exceptions raised in callbacks are reported through the
    same handler as slash commands, so users get a reference ID and Sentry gets the traceback.
    """

    denied_message = "These controls belong to someone else."

    def __init__(self, *, invoker_id: int | None = None, timeout: float | None = 180.0) -> None:
        super().__init__(timeout=timeout)
        self.invoker_id = invoker_id
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.invoker_id is not None and interaction.user.id != self.invoker_id:
            await interaction.response.send_message(self.denied_message, ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        disable_items(self)
        if self.message is not None:
            with contextlib.suppress(discord.HTTPException):
                await self.message.edit(view=self)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: Item[Any],
    ) -> None:
        await handle_app_command_error(interaction, error)
