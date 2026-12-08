"""Feature module registry: the single source of truth for per-guild module toggles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

import discord
from discord.ext import commands

from core.exceptions import ModuleDisabled

if TYPE_CHECKING:
    from discord.ext.commands import Context


@dataclass(frozen=True, slots=True)
class ModuleSpec:
    """Static description of a toggleable feature module."""

    name: str
    label: str
    description: str
    emoji: str
    default_enabled: bool = True


MODULES: dict[str, ModuleSpec] = {
    spec.name: spec
    for spec in (
        ModuleSpec("moderation", "Moderation", "Kick, ban, timeout, roles, announcements", "🛡️"),
        ModuleSpec("selfroles", "Self Roles", "Member-assignable role menus", "🎭"),
        ModuleSpec("warnings", "Warnings", "Warning points, decay and auto-escalation", "⚠️"),
        ModuleSpec("cases", "Cases", "Moderation case lookup and editing", "🗂️"),
        ModuleSpec("auditlog", "Audit Log", "Passive server event logging", "📜"),
        ModuleSpec("cleanup", "Cleanup", "Message purge suite", "🧹"),
        ModuleSpec("reminders", "Reminders", "Personal and recurring reminders", "⏰"),
        ModuleSpec("welcome", "Welcome", "Greet new members in a channel", "👋"),
        ModuleSpec("fun", "Fun", "Games and entertainment", "🎲"),
        ModuleSpec("general", "General", "Info, polls and utility commands", "🧰"),
    )
}


async def ensure_module_enabled(ctx: Context, module_name: str) -> bool:
    """Raise :class:`ModuleDisabled` when ``module_name`` is off in the invoking guild.

    Bot owners and server administrators always bypass module toggles so they can't lock
    themselves out of the settings they need to re-enable a module.
    """
    if ctx.guild is None:
        return True
    if ctx.bot.config.is_owner(ctx.author.id):
        return True
    if isinstance(ctx.author, discord.Member) and ctx.author.guild_permissions.administrator:
        return True
    if not await ctx.bot.guild_repo.is_module_enabled(ctx.guild.id, module_name):
        raise ModuleDisabled(module_name)
    return True


class ModuleCog(commands.Cog):
    """Cog base class gating every command behind its module's per-guild toggle."""

    module_name: ClassVar[str]

    async def cog_check(self, ctx: Context) -> bool:
        return await ensure_module_enabled(ctx, self.module_name)
