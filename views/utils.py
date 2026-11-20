"""Helpers shared by interactive views."""

from __future__ import annotations

import discord
from discord.ui.select import BaseSelect


def disable_items(view: discord.ui.View) -> None:
    """Disable every button and select menu in ``view``."""
    for item in view.children:
        if isinstance(item, discord.ui.Button | BaseSelect):
            item.disabled = True
