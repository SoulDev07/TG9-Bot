"""Role hierarchy validation for moderation actions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from core.exceptions import HierarchyError

if TYPE_CHECKING:
    from core.context import GuildContext


def validate_hierarchy(ctx: GuildContext, target: discord.Member) -> None:
    """Check that the invoker and the bot may act on ``target``.

    Raises:
        HierarchyError: If the target is protected or outranks the invoker or the bot.
    """
    guild = ctx.guild
    author = ctx.author

    if target.id == guild.owner_id:
        raise HierarchyError("You cannot perform moderation actions against the server owner.")
    if target.id == guild.me.id:
        raise HierarchyError("I cannot perform moderation actions against myself.")
    if target.id == author.id:
        raise HierarchyError("You cannot perform moderation actions against yourself.")

    can_override = ctx.bot.config.is_owner(author.id) or author.id == guild.owner_id
    if not can_override and author.top_role <= target.top_role:
        raise HierarchyError(
            f"Your highest role ({author.top_role.mention}) must be strictly higher than "
            f"{target.mention}'s highest role ({target.top_role.mention})."
        )

    if guild.me.top_role <= target.top_role:
        raise HierarchyError(
            f"My highest role ({guild.me.top_role.mention}) must be strictly higher than "
            f"{target.mention}'s highest role ({target.top_role.mention}) to take action."
        )
