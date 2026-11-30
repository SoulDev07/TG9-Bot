"""Configuration of the administrator and moderator roles recognised by the bot."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from core.db.models import RoleType
from core.embeds import info_embed, success_embed
from core.exceptions import UserFacingError
from core.modules import ModuleCog

if TYPE_CHECKING:
    from bot import Tg9Bot

StaffRole = Literal["admin", "mod"]


class StaffRoles(ModuleCog, name="staffroles"):
    """Administrator & Moderator Role Configuration"""

    module_name = "moderation"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    @commands.hybrid_group(
        name="roles",
        aliases=["role"],
        description="Manage administrative and moderator roles for this server",
    )
    @discord.app_commands.default_permissions(manage_guild=True)
    @commands.guild_only()
    async def roles(self, ctx: GuildContext) -> None:
        """Manage administrative and moderator roles for this server."""
        if ctx.invoked_subcommand is None:
            await ctx.send(
                embed=info_embed(
                    title="Server Role Configuration",
                    description=(
                        "Subcommands available:\n"
                        "• `/roles add <type> <role>`: Add an Administrator or Moderator role\n"
                        "• `/roles remove <type> <role>`: Remove a registered role\n"
                        "• `/roles list`: List all configured roles"
                    ),
                )
            )

    @roles.command(
        name="add",
        description="Configure an Administrator or Moderator role for the bot",
    )
    @commands.guild_only()
    @checks.admin_or_permissions(administrator=True)
    async def roles_add(self, ctx: GuildContext, role_type: StaffRole, role: discord.Role) -> None:
        """Add a role to the guild's administrator or moderator list."""
        await self.bot.guild_repo.add_role(ctx.guild.id, role.id, RoleType(role_type))
        await ctx.send(
            embed=success_embed(
                title="Role Configured",
                description=(
                    f"Successfully registered {role.mention} as a **{role_type.upper()}** role."
                ),
            )
        )

    @roles.command(
        name="remove",
        description="Remove an Administrator or Moderator role configuration",
    )
    @commands.guild_only()
    @checks.admin_or_permissions(administrator=True)
    async def roles_remove(
        self, ctx: GuildContext, role_type: StaffRole, role: discord.Role
    ) -> None:
        """Remove a role from the guild's administrator or moderator list."""
        removed = await self.bot.guild_repo.remove_role(ctx.guild.id, role.id, RoleType(role_type))
        if not removed:
            raise UserFacingError(
                f"{role.mention} is not registered as a {role_type.capitalize()} role.",
                title="Role Not Found",
            )
        await ctx.send(
            embed=success_embed(
                title="Role Removed",
                description=f"Successfully removed {role.mention} from **{role_type.upper()}** roles.",
            )
        )

    @roles.command(name="list", description="List configured administrator and moderator roles")
    @commands.guild_only()
    @checks.mod_or_permissions()
    async def roles_list(self, ctx: GuildContext) -> None:
        """List configured administrator and moderator roles for this server."""
        configured = await self.bot.guild_repo.get_all_roles(ctx.guild.id)

        def mentions(role_type: RoleType) -> str:
            rendered = []
            for role_id in sorted(configured.get(role_type, set())):
                role = ctx.guild.get_role(role_id)
                rendered.append(role.mention if role else f"`{role_id}` (deleted)")
            return ", ".join(rendered) if rendered else "None configured"

        await ctx.send(
            embed=info_embed(
                title=f"Configured Roles: {ctx.guild.name}",
                fields=[
                    ("Administrator Roles", mentions(RoleType.ADMIN), False),
                    ("Moderator Roles", mentions(RoleType.MOD), False),
                ],
            )
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(StaffRoles(bot))
