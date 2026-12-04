"""Command checks and permission predicates."""

from __future__ import annotations

import enum
from collections.abc import Callable
from typing import Any
from weakref import WeakKeyDictionary

import discord
from discord.ext.commands import Context, check

from core.exceptions import MissingRoleOrPermission, UserNotGuildOwner, UserNotOwner

type CheckDecorator = Callable[[Any], Any]
"""A `commands.check` decorator; the wrapped command type is deliberately left open."""


_CTX_PRIVILEGE_CACHE: WeakKeyDictionary[Context, PrivilegeLevel] = WeakKeyDictionary()


class PrivilegeLevel(enum.IntEnum):
    """Hierarchical privilege tiers for bot permission evaluation."""

    NONE = 0
    MOD = 1
    ADMIN = 2
    GUILD_OWNER = 3
    BOT_OWNER = 4

    @classmethod
    async def from_ctx(cls, ctx: Context) -> PrivilegeLevel:
        """Resolve the effective PrivilegeLevel of the command invoker."""
        try:
            cached = _CTX_PRIVILEGE_CACHE.get(ctx)
        except TypeError:
            cached = None
        if cached is not None:
            return cached

        level = await cls._resolve_ctx(ctx)
        try:
            _CTX_PRIVILEGE_CACHE[ctx] = level
        except TypeError:
            pass
        return level

    @classmethod
    async def _resolve_ctx(cls, ctx: Context) -> PrivilegeLevel:
        if ctx.bot.config.is_owner(ctx.author.id):
            return cls.BOT_OWNER

        member = ctx.author
        if ctx.guild is None or not isinstance(member, discord.Member):
            return cls.NONE

        if member.id == ctx.guild.owner_id:
            return cls.GUILD_OWNER

        guild_repo = ctx.bot.guild_repo
        if member.guild_permissions.administrator or await guild_repo.has_role_type(
            member, "admin"
        ):
            return cls.ADMIN

        if member.guild_permissions.manage_guild or await guild_repo.has_role_type(member, "mod"):
            return cls.MOD

        return cls.NONE


def get_audit_reason(
    author: discord.User | discord.Member,
    reason: str,
    max_length: int = 512,
) -> str:
    """Format an audit log reason with moderator identity and reason."""
    return f"Action by {author} ({author.id}): {reason}"[:max_length]


def is_owner() -> CheckDecorator:
    """Restrict a command to registered bot owners."""

    async def predicate(ctx: Context) -> bool:
        if await PrivilegeLevel.from_ctx(ctx) < PrivilegeLevel.BOT_OWNER:
            raise UserNotOwner()
        return True

    return check(predicate)


def guildowner() -> CheckDecorator:
    """Restrict a command to the server owner (bot owners always pass)."""

    async def predicate(ctx: Context) -> bool:
        if await PrivilegeLevel.from_ctx(ctx) < PrivilegeLevel.GUILD_OWNER:
            raise UserNotGuildOwner()
        return True

    return check(predicate)


def _tier_or_permissions(
    level: PrivilegeLevel, role_type: str, perms: dict[str, bool]
) -> CheckDecorator:
    """Pass for members at ``level`` or above, or holding every Discord permission in ``perms``."""
    required = discord.Permissions(**perms)

    async def predicate(ctx: Context) -> bool:
        if not ctx.guild:
            return True

        if await PrivilegeLevel.from_ctx(ctx) >= level:
            return True

        author = ctx.author
        if (
            perms
            and isinstance(author, discord.Member)
            and author.guild_permissions.is_superset(required)
        ):
            return True

        raise MissingRoleOrPermission(role_type, [name for name, needed in perms.items() if needed])

    return check(predicate)


def admin_or_permissions(**perms: bool) -> CheckDecorator:
    """Require an admin role, or the given Discord permissions."""
    return _tier_or_permissions(PrivilegeLevel.ADMIN, "admin", perms)


def mod_or_permissions(**perms: bool) -> CheckDecorator:
    """Require a mod or admin role, Manage Server, or the given Discord permissions."""
    return _tier_or_permissions(PrivilegeLevel.MOD, "mod", perms)
