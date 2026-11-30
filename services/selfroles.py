"""Self-assignable role rules.

Safety is evaluated every time roles are offered or assigned, not only when a role is configured:
an admin may later grant a configured role dangerous permissions, and members must never be able
to self-assign it after that.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from core.db.models import RoleType

if TYPE_CHECKING:
    from bot import Tg9Bot

DANGEROUS_ROLE_PERMISSIONS = discord.Permissions(
    administrator=True,
    manage_guild=True,
    ban_members=True,
    kick_members=True,
    manage_roles=True,
)
"""Roles carrying any of these permissions can never be self-assignable."""


def unassignable_reason(role: discord.Role) -> str | None:
    """Why ``role`` can never be self-assigned, or ``None`` when its own properties are fine."""
    if role.is_default():
        return "The `@everyone` role cannot be made self-assignable."
    if role.managed:
        return "Managed integration/bot roles cannot be self-assigned."
    if role.permissions.value & DANGEROUS_ROLE_PERMISSIONS.value:
        return (
            f"Role {role.mention} carries administrative or moderation permissions. "
            "For server safety, it cannot be a self-assignable role."
        )
    return None


def is_assignable(guild: discord.Guild, role: discord.Role) -> bool:
    """Whether the bot may hand ``role`` to members right now."""
    return unassignable_reason(role) is None and role < guild.me.top_role


async def assignable_selfroles(bot: Tg9Bot, guild: discord.Guild) -> list[discord.Role]:
    """Configured self-roles that are safe and assignable at this moment, in a stable order."""
    role_ids = await bot.guild_repo.get_roles(guild.id, RoleType.SELFROLE)
    roles = (guild.get_role(rid) for rid in sorted(role_ids))
    return [role for role in roles if role is not None and is_assignable(guild, role)]
