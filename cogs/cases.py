"""ModLog case auditing and history search commands."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core import checks
from core.cards import NO_MENTIONS, modlog_case_card
from core.context import GuildContext
from core.embeds import error_embed, info_embed, success_embed
from core.logger import get_logger
from core.modules import ModuleCog
from services.moderation import edit_case_reason
from views.cases import CaseHistoryPaginationView

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()


class Cases(ModuleCog, name="cases"):
    """ModLog Case Management & Audit Search"""

    module_name = "cases"

    def __init__(self, bot: Tg9Bot):
        self.bot = bot

    @commands.hybrid_group(
        name="case",
        description="Manage and view individual moderation cases",
    )
    @discord.app_commands.default_permissions(manage_messages=True)
    @commands.guild_only()
    @checks.mod_or_permissions()
    async def case_group(self, ctx: GuildContext):
        """Manage and view individual moderation cases."""
        if ctx.invoked_subcommand is None:
            embed = info_embed(
                title="ModLog Case Management",
                description=(
                    "Subcommands available:\n"
                    "• `/case view <case_id>`: Look up details of a past moderation case\n"
                    "• `/case edit <case_id> <new_reason>`: Live-edit case reason and audit card"
                ),
            )
            await ctx.send(embed=embed)

    @case_group.command(name="view", description="Look up details of a past moderation case")
    @commands.guild_only()
    @checks.mod_or_permissions()
    async def case_view(self, ctx: GuildContext, case_id: int):
        """Look up details of a past moderation case."""
        case = await self.bot.case_repo.get_case(ctx.guild.id, case_id)
        if not case:
            await ctx.send(
                embed=error_embed(description=f"Case #{case_id} was not found for this server.")
            )
            return

        target: discord.Member | discord.User | None = ctx.guild.get_member(case.user_id)
        if not target:
            with contextlib.suppress(discord.HTTPException):
                target = await self.bot.fetch_user(case.user_id)

        mod: discord.Member | discord.User | None = ctx.guild.get_member(case.moderator_id)
        if not mod:
            with contextlib.suppress(discord.HTTPException):
                mod = await self.bot.fetch_user(case.moderator_id)

        await ctx.send(
            view=modlog_case_card(case, user=target, moderator=mod),
            allowed_mentions=NO_MENTIONS,
        )

    @case_group.command(
        name="edit",
        description="Update the reason for a moderation case and edit its live audit log",
    )
    @commands.guild_only()
    @checks.mod_or_permissions()
    async def case_edit(self, ctx: GuildContext, case_id: int, *, new_reason: str):
        """Update the reason for a moderation case and edit its live audit log."""
        success, message, _ = await edit_case_reason(ctx, case_id, new_reason=new_reason)
        if success:
            await ctx.send(
                embed=success_embed(
                    title="Case Updated",
                    description=message,
                    fields=[("New Reason", new_reason, False)],
                )
            )
        else:
            await ctx.send(embed=error_embed(description=message))

    @commands.hybrid_group(
        name="cases",
        aliases=["infractions", "modlogs"],
        description="Search and view member moderation history",
    )
    @discord.app_commands.default_permissions(manage_messages=True)
    @commands.guild_only()
    @checks.mod_or_permissions()
    async def cases_group(self, ctx: GuildContext):
        """Search and view member moderation history."""
        if ctx.invoked_subcommand is None:
            embed = info_embed(
                title="Moderation Case Search",
                description="Use `/cases user <target_member>` to view all recorded infractions.",
            )
            await ctx.send(embed=embed)

    @cases_group.command(
        name="user",
        description="Shows warning, kick, and ban history for a specific member",
    )
    @commands.guild_only()
    @checks.mod_or_permissions()
    async def cases_user(self, ctx: GuildContext, member: discord.Member | discord.User):
        """Shows warning, kick, and ban history for a specific member with pagination."""
        cases = await self.bot.case_repo.get_cases_for_user(ctx.guild.id, member.id)
        if not cases:
            await ctx.send(
                embed=info_embed(
                    title=f"Moderation History: {member}",
                    description=f"No moderation cases recorded for {member.mention}.",
                )
            )
            return

        view = CaseHistoryPaginationView(
            cases=cases,
            target_user=member,
            invoker_id=ctx.author.id,
            page_size=5,
        )
        embed = view.build_embed()
        if view.total_pages > 1:
            view.message = await ctx.send(embed=embed, view=view)
        else:
            await ctx.send(embed=embed)


async def setup(bot: Tg9Bot):
    await bot.add_cog(Cases(bot))
