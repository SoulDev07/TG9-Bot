"""Self-assignable roles: the member picker and the admin configuration commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from core.db.models import RoleType
from core.embeds import info_embed, make_embed, success_embed
from core.exceptions import UserFacingError
from core.logger import get_logger
from core.modules import ModuleCog
from services.selfroles import assignable_selfroles, unassignable_reason
from views.selfroles import PICKER_EMBED_DESCRIPTION, PersistentSelfRoleView, SelfRoleSelectView

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()


class SelfRoles(ModuleCog, name="selfroles"):
    """Self-Assignable Roles"""

    module_name = "selfroles"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        """Register the persistent picker button so old posted menus keep working."""
        self.bot.add_view(PersistentSelfRoleView())

    @commands.hybrid_command(
        name="selfroles",
        aliases=["selfrolemenu", "rolesmenu"],
        description="Open the interactive self-assignable role picker",
    )
    @commands.guild_only()
    async def selfroles(self, ctx: GuildContext) -> None:
        """Open the interactive self-assignable role picker."""
        roles = await assignable_selfroles(self.bot, ctx.guild)
        if not roles:
            raise UserFacingError(
                "This server has no self-assignable roles available right now. Roles that were "
                "deleted, placed above my highest role or given moderation permissions are not "
                "offered.\nAdministrators can add roles with `/selfrole add <role>`.",
                title="No Self-Roles Available",
            )
        embed = make_embed(title="🎭 Self-Assignable Roles", description=PICKER_EMBED_DESCRIPTION)
        await ctx.send(
            embed=embed, view=SelfRoleSelectView(roles=roles, member=ctx.author), ephemeral=True
        )

    @commands.hybrid_group(
        name="selfrole",
        description="Manage self-assignable role options for this server",
    )
    @discord.app_commands.default_permissions(manage_roles=True)
    @commands.guild_only()
    async def selfrole_group(self, ctx: GuildContext) -> None:
        """Manage self-assignable role options for this server."""
        if ctx.invoked_subcommand is None:
            await ctx.send(
                embed=info_embed(
                    title="Self-Assignable Roles Configuration",
                    description=(
                        "Available commands:\n"
                        "• `/selfrole add <role>`: Add a role to the self-assignable list\n"
                        "• `/selfrole remove <role>`: Remove a role from the self-assignable list\n"
                        "• `/selfrole list`: View all configured self-roles\n"
                        "• `/selfrole post [channel]`: Post a permanent role picker card\n"
                        "• `/selfroles`: Open the member role picker"
                    ),
                )
            )

    @selfrole_group.command(
        name="add",
        description="Add a role to the server's self-assignable roles pool",
    )
    @commands.guild_only()
    @checks.admin_or_permissions(manage_roles=True)
    async def selfrole_add(self, ctx: GuildContext, role: discord.Role) -> None:
        """Add a role to the server's self-assignable roles pool."""
        if (reason := unassignable_reason(role)) is not None:
            raise UserFacingError(reason, title="Invalid Role")

        if role >= ctx.guild.me.top_role:
            raise UserFacingError(
                f"My highest role must be placed higher than {role.mention} in server settings.",
                title="Role Hierarchy Error",
            )
        if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
            raise UserFacingError(
                f"You cannot configure {role.mention} as a self-role because it is higher than "
                "or equal to your highest role.",
                title="Role Hierarchy Error",
            )

        await self.bot.guild_repo.add_role(ctx.guild.id, role.id, RoleType.SELFROLE)
        logger.info(
            "selfrole_added", guild_id=ctx.guild.id, role_id=role.id, moderator=str(ctx.author)
        )
        await ctx.send(
            embed=success_embed(
                title="Self-Role Added",
                description=f"Successfully registered {role.mention} as a self-assignable role.",
            )
        )

    @selfrole_group.command(
        name="remove",
        description="Remove a role from the server's self-assignable roles pool",
    )
    @commands.guild_only()
    @checks.admin_or_permissions(manage_roles=True)
    async def selfrole_remove(self, ctx: GuildContext, role: discord.Role) -> None:
        """Remove a role from the server's self-assignable roles pool."""
        removed = await self.bot.guild_repo.remove_role(ctx.guild.id, role.id, RoleType.SELFROLE)
        if not removed:
            raise UserFacingError(
                f"{role.mention} is not currently registered as a self-assignable role.",
                title="Role Not Configured",
            )

        logger.info(
            "selfrole_removed", guild_id=ctx.guild.id, role_id=role.id, moderator=str(ctx.author)
        )
        await ctx.send(
            embed=success_embed(
                title="Self-Role Removed",
                description=f"Successfully removed {role.mention} from self-assignable roles.",
            )
        )

    @selfrole_group.command(
        name="list",
        description="List all self-assignable roles configured on this server",
    )
    @commands.guild_only()
    @checks.mod_or_permissions()
    async def selfrole_list(self, ctx: GuildContext) -> None:
        """List all self-assignable roles configured on this server."""
        role_ids = await self.bot.guild_repo.get_roles(ctx.guild.id, RoleType.SELFROLE)
        if not role_ids:
            await ctx.send(
                embed=info_embed(
                    title=f"Self-Roles: {ctx.guild.name}",
                    description="No self-assignable roles have been configured yet.",
                )
            )
            return

        lines = []
        for rid in sorted(role_ids):
            role = ctx.guild.get_role(rid)
            if role is None:
                lines.append(f"• Deleted Role (`{rid}`)")
            elif unassignable_reason(role) is not None or role >= ctx.guild.me.top_role:
                lines.append(f"• {role.mention} (`{role.id}`) ⚠️ currently not offered")
            else:
                lines.append(f"• {role.mention} (`{role.id}`)")

        await ctx.send(
            embed=info_embed(
                title=f"Self-Assignable Roles ({len(lines)})",
                description="\n".join(lines),
            )
        )

    @selfrole_group.command(
        name="post",
        description="Post a permanent self-roles announcement card with an interactive button",
    )
    @commands.guild_only()
    @checks.admin_or_permissions(manage_roles=True)
    async def selfrole_post(
        self,
        ctx: GuildContext,
        channel: discord.TextChannel | None = None,
        *,
        title: str = "🎭 Self-Assignable Roles",
    ) -> None:
        """Post a permanent self-roles announcement card with an interactive button."""
        target_channel = channel or ctx.channel
        if not isinstance(target_channel, discord.TextChannel):
            raise UserFacingError("Must post to a text channel.", title="Invalid Channel")

        if not await self.bot.guild_repo.get_roles(ctx.guild.id, RoleType.SELFROLE):
            raise UserFacingError(
                "Configure at least one role with `/selfrole add <role>` before posting the menu.",
                title="No Self-Roles Configured",
            )

        await target_channel.send(
            embed=make_embed(
                title=title,
                description=(
                    "Click the **Pick Roles** button below to open your personalized role menu.\n"
                    "You can select or remove roles at any time."
                ),
            ),
            view=PersistentSelfRoleView(),
        )
        await ctx.send(
            embed=success_embed(
                title="Role Card Posted",
                description=f"Successfully deployed the self-roles card to {target_channel.mention}.",
            )
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(SelfRoles(bot))
