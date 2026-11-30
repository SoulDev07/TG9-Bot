"""Role hierarchy validation for moderation actions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from core.exceptions import HierarchyError

if TYPE_CHECKING:
    from bot import Tg9Bot


def validate_hierarchy(
    bot: Tg9Bot,
    guild: discord.Guild,
    actor: discord.Member | discord.User,
    target: discord.Member,
) -> None:
    """Check that ``actor`` and the bot may act on ``target``.

    Raises:
        HierarchyError: If the target is protected or outranks the actor or the bot.
    """
    if target.id == guild.owner_id:
        raise HierarchyError("You cannot perform moderation actions against the server owner.")
    if target.id == guild.me.id:
        raise HierarchyError("I cannot perform moderation actions against myself.")
    if target.id == actor.id:
        raise HierarchyError("You cannot perform moderation actions against yourself.")

    can_override = bot.config.is_owner(actor.id) or actor.id == guild.owner_id
    if not can_override and isinstance(actor, discord.Member) and actor.top_role <= target.top_role:
        raise HierarchyError(
            f"Your highest role ({actor.top_role.mention}) must be strictly higher than "
            f"{target.mention}'s highest role ({target.top_role.mention})."
        )

    if guild.me.top_role <= target.top_role:
        raise HierarchyError(
            f"My highest role ({guild.me.top_role.mention}) must be strictly higher than "
            f"{target.mention}'s highest role ({target.top_role.mention}) to take action."
        )
