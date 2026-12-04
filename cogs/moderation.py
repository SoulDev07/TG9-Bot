"""Member moderation actions: timeouts, kicks, bans and their automated expiry."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord
import humanize
from discord.ext import commands, tasks

from core import checks
from core.context import GuildContext
from core.converters import Duration, Snowflake, SnowflakeList, TimeoutDuration
from core.embeds import EmbedColor, make_embed, success_embed
from core.errors import report_error
from core.logger import get_logger
from core.modules import ModuleCog
from views.confirm import ConfirmView

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()


class Moderation(ModuleCog, name="moderation"):
    """Core Moderation Commands"""

    module_name = "moderation"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        """Start the tempban expiry worker when the cog is loaded."""
        self.tempban_unban_worker.start()

    async def cog_unload(self) -> None:
        """Cancel background tasks when the cog is unloaded."""
        self.tempban_unban_worker.cancel()

    @tasks.loop(seconds=30.0)
    async def tempban_unban_worker(self) -> None:
        """Periodic background worker checking and unbanning expired tempbans."""
        now = datetime.now(UTC)
        try:
            expired = await self.bot.tempban_repo.get_expired_tempbans(now)
        except Exception as exc:
            report_error(exc, source="task", command="tempban_unban_worker")
            return

        if not expired:
            return

        outcomes = await asyncio.gather(
            *(
                self.bot.moderation.expire_tempban(guild_id, user_id, reason, now)
                for guild_id, user_id, reason in expired
            ),
            return_exceptions=True,
        )
        for (guild_id, user_id, _reason), outcome in zip(expired, outcomes, strict=True):
            if isinstance(outcome, BaseException):
                report_error(
                    outcome,
                    source="task",
                    command="tempban_unban_worker",
                    guild_id=guild_id,
                    user_id=user_id,
                )

    @tempban_unban_worker.before_loop
    async def before_tempban_worker(self) -> None:
        await self.bot.wait_until_ready()

    @commands.hybrid_command(
        name="timeout",
        aliases=["mute"],
        description="Place a member in temporary server timeout",
    )
    @discord.app_commands.describe(
        member="The member to place in timeout",
        duration="Duration of timeout (e.g. '10m', '1h', '1d', max: 28 days)",
        reason="Reason for the timeout",
    )
    @discord.app_commands.default_permissions(moderate_members=True)
    @commands.guild_only()
    @commands.bot_has_permissions(moderate_members=True)
    @checks.mod_or_permissions(moderate_members=True)
    async def timeout(
        self,
        ctx: GuildContext,
        member: discord.Member,
        duration: TimeoutDuration = timedelta(hours=1),
        *,
        reason: str = "Not specified",
    ) -> None:
        """Place a member in temporary server timeout."""
        case, readable_dur = await self.bot.moderation.timeout(
            ctx.guild, ctx.author, member, duration, reason
        )
        await ctx.send(
            embed=success_embed(
                title="Member Timed Out",
                description=(
                    f"**{member}** was timed out by **{ctx.author}**! (Case #{case.case_number})"
                ),
                fields=[("Duration", readable_dur, True), ("Reason", reason, False)],
            )
        )

    @commands.hybrid_command(
        name="untimeout",
        aliases=["unmute"],
        description="Remove a temporary timeout from a member",
    )
    @discord.app_commands.describe(
        member="The member whose timeout to revoke",
        reason="Reason for removing the timeout",
    )
    @discord.app_commands.default_permissions(moderate_members=True)
    @commands.guild_only()
    @commands.bot_has_permissions(moderate_members=True)
    @checks.mod_or_permissions(moderate_members=True)
    async def untimeout(
        self,
        ctx: GuildContext,
        member: discord.Member,
        *,
        reason: str = "Timeout removed",
    ) -> None:
        """Remove a temporary timeout from a member."""
        case = await self.bot.moderation.untimeout(ctx.guild, ctx.author, member, reason)
        await ctx.send(
            embed=success_embed(
                title="Timeout Revoked",
                description=(
                    f"Timeout removed for **{member}** by **{ctx.author}**! "
                    f"(Case #{case.case_number})"
                ),
                fields=[("Reason", reason, False)],
            )
        )

    @commands.hybrid_command(name="kick", description="Kick a user out of the server")
    @discord.app_commands.default_permissions(kick_members=True)
    @commands.guild_only()
    @commands.bot_has_permissions(kick_members=True)
    @checks.mod_or_permissions(kick_members=True)
    async def kick(
        self,
        ctx: GuildContext,
        member: discord.Member,
        *,
        reason: str = "Not specified",
    ) -> None:
        """Kick a user out of the server."""
        case = await self.bot.moderation.kick(ctx.guild, ctx.author, member, reason)
        await ctx.send(
            embed=success_embed(
                title="User Kicked!",
                description=(
                    f"**{member}** was kicked by **{ctx.author}**! (Case #{case.case_number})"
                ),
                fields=[("Reason", reason, False)],
            )
        )

    @commands.hybrid_command(name="ban", description="Bans a user from the server")
    @discord.app_commands.default_permissions(ban_members=True)
    @commands.guild_only()
    @commands.bot_has_permissions(ban_members=True)
    @checks.mod_or_permissions(ban_members=True)
    async def ban(
        self,
        ctx: GuildContext,
        member: discord.Member,
        *,
        reason: str = "Not specified",
    ) -> None:
        """Bans a user from the server."""
        case = await self.bot.moderation.ban(ctx.guild, ctx.author, member, reason)
        await ctx.send(
            embed=success_embed(
                title="User Banned!",
                description=(
                    f"**{member}** was banned by **{ctx.author}**! (Case #{case.case_number})"
                ),
                fields=[("Reason", reason, False)],
            )
        )

    @commands.hybrid_command(
        name="softban",
        description="Bans and immediately unbans a user to purge recent chat messages",
    )
    @discord.app_commands.describe(
        member="The member to softban",
        days="Days of message history to purge (1 to 7, default: 1)",
        reason="Reason for the softban",
    )
    @discord.app_commands.default_permissions(ban_members=True)
    @commands.guild_only()
    @commands.bot_has_permissions(ban_members=True)
    @checks.mod_or_permissions(ban_members=True)
    async def softban(
        self,
        ctx: GuildContext,
        member: discord.Member,
        days: commands.Range[int, 1, 7] = 1,
        *,
        reason: str = "Not specified",
    ) -> None:
        """Bans and immediately unbans a user to purge their recent chat messages."""
        case, unbanned = await self.bot.moderation.softban(
            ctx.guild, ctx.author, member, days=days, reason=reason
        )
        days_label = f"{days} day{'s' if days > 1 else ''}"
        fields = [("Reason", reason, False)]
        if not unbanned:
            fields.append(
                (
                    "⚠️ Still banned",
                    "Discord refused the unban, so this member remains banned. "
                    f"Unban them with `/unban {member.id}`.",
                    False,
                )
            )
        await ctx.send(
            embed=success_embed(
                title="User Softbanned" if unbanned else "User Banned (Softban Incomplete)",
                description=(
                    f"**{member}** was softbanned by **{ctx.author}**!\n"
                    f"(Purged {days_label} of messages • Case #{case.case_number})"
                ),
                fields=fields,
            )
        )

    @commands.hybrid_command(
        name="tempban",
        description="Temporarily ban a user with automated expiration unban",
    )
    @discord.app_commands.describe(
        member="The member to temporarily ban",
        duration="Duration of the ban (e.g., 1h, 1d, 3d, 1w)",
        reason="Reason for the tempban",
    )
    @discord.app_commands.default_permissions(ban_members=True)
    @commands.guild_only()
    @commands.bot_has_permissions(ban_members=True)
    @checks.mod_or_permissions(ban_members=True)
    async def tempban(
        self,
        ctx: GuildContext,
        member: discord.Member,
        duration: Duration,
        *,
        reason: str = "Not specified",
    ) -> None:
        """Temporarily bans a member with automated unban after expiration."""
        case, unban_at = await self.bot.moderation.tempban(
            ctx.guild, ctx.author, member, duration, reason
        )
        unban_ts = int(unban_at.timestamp())
        await ctx.send(
            embed=success_embed(
                title="User Temporarily Banned",
                description=(
                    f"**{member}** was tempbanned by **{ctx.author}**! (Case #{case.case_number})"
                ),
                fields=[
                    ("Duration", humanize.precisedelta(duration), True),
                    ("Expires", f"<t:{unban_ts}:R> (<t:{unban_ts}:F>)", True),
                    ("Reason", reason, False),
                ],
            )
        )

    @commands.hybrid_command(
        name="unban",
        description="Unban a user by ID with optional one-time reinvite link",
    )
    @discord.app_commands.describe(
        user_id="The Discord user ID to unban",
        reinvite="Whether to create and DM a one-time server invite link",
        reason="Reason for unbanning",
    )
    @discord.app_commands.default_permissions(ban_members=True)
    @commands.guild_only()
    @commands.bot_has_permissions(ban_members=True)
    @checks.mod_or_permissions(ban_members=True)
    async def unban(
        self,
        ctx: GuildContext,
        user_id: Snowflake,
        reinvite: bool = False,
        *,
        reason: str = "Not specified",
    ) -> None:
        """Unbans a user by their user ID with optional invite link delivery."""
        user, reinvited, case = await self.bot.moderation.unban(
            ctx.guild,
            ctx.author,
            user_id,
            reinvite=reinvite,
            reason=reason,
            channel=ctx.channel if isinstance(ctx.channel, discord.TextChannel) else None,
        )

        display_name = f"**{user.name}** (`{user.id}`)" if user else f"User ID `{user_id}`"
        fields = [("Reason", reason, False)]
        if reinvite:
            status_text = "Delivered via DM" if reinvited else "Failed (DMs disabled)"
            fields.append(("One-Time Reinvite", status_text, True))

        await ctx.send(
            embed=success_embed(
                title="User Unbanned",
                description=(
                    f"{display_name} was unbanned by **{ctx.author}**! (Case #{case.case_number})"
                ),
                fields=fields,
            )
        )

    @commands.hybrid_command(
        name="hackban",
        description="Pre-ban a malicious user ID before they join the server",
    )
    @discord.app_commands.describe(
        user_id="The numeric Discord user ID to pre-ban",
        reason="Reason for pre-ban",
    )
    @discord.app_commands.default_permissions(ban_members=True)
    @commands.guild_only()
    @commands.bot_has_permissions(ban_members=True)
    @checks.mod_or_permissions(ban_members=True)
    async def hackban(
        self,
        ctx: GuildContext,
        user_id: Snowflake,
        *,
        reason: str = "Pre-emptive hackban",
    ) -> None:
        """Bans a user ID before they join the guild."""
        user, case = await self.bot.moderation.hackban(ctx.guild, ctx.author, user_id, reason)
        display = f"**{user}** (`{user.id}`)" if user else f"User ID `{user_id}`"
        await ctx.send(
            embed=success_embed(
                title="User Pre-emptively Banned",
                description=(
                    f"{display} was banned by **{ctx.author}**! (Case #{case.case_number})"
                ),
                fields=[("Reason", reason, False)],
            )
        )

    @commands.hybrid_command(
        name="massban",
        description="Ban multiple user IDs in bulk with interactive confirmation",
    )
    @discord.app_commands.describe(
        user_ids="Space-separated Discord user IDs to ban",
        reason="Reason for mass ban",
    )
    @discord.app_commands.default_permissions(administrator=True)
    @commands.guild_only()
    @commands.bot_has_permissions(ban_members=True, manage_guild=True)
    @checks.admin_or_permissions(administrator=True)
    async def massban(
        self,
        ctx: GuildContext,
        user_ids: SnowflakeList,
        *,
        reason: str = "Massban operation",
    ) -> None:
        """Ban multiple user IDs in bulk with ConfirmView safety."""
        view = ConfirmView(
            invoker_id=ctx.author.id,
            confirm_label=f"Massban {len(user_ids)} Users",
        )
        prompt_msg = await ctx.send(
            embed=make_embed(
                title="⚠️ Confirm Mass Ban",
                description=(
                    f"Are you sure you want to permanently ban **{len(user_ids)}** user(s)?\n"
                    f"**Reason:** {reason}\n\n"
                    "This action cannot be undone automatically."
                ),
                color=EmbedColor.WARNING,
            ),
            view=view,
        )
        await view.wait()

        if not view.value:
            await prompt_msg.edit(
                embed=make_embed(
                    title="Mass Ban Cancelled",
                    description="The mass ban operation was aborted.",
                    color=EmbedColor.INFO,
                ),
                view=None,
            )
            return

        result = await self.bot.moderation.massban(
            ctx.guild, ctx.author, user_ids=user_ids, reason=reason
        )
        banned_preview = ", ".join(str(uid) for uid in result.banned[:15])
        if len(result.banned) > 15:
            banned_preview += f" ...and {len(result.banned) - 15} more"

        await prompt_msg.edit(
            embed=success_embed(
                title="Mass Ban Complete",
                description=(
                    f"Successfully banned **{len(result.banned)}** users. "
                    f"Failed or skipped: **{len(result.failed)}**."
                ),
                fields=[
                    ("Banned IDs", f"`{banned_preview}`" if result.banned else "None", False),
                    ("Reason", reason, False),
                ],
            ),
            view=None,
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Moderation(bot))
