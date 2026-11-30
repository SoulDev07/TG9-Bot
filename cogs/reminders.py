"""User reminders, timers, and scheduled broadcast messaging."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord
import humanize
from discord.ext import commands, tasks

from core import checks
from core.context import BotContext, GuildContext
from core.converters import ReminderDuration, RepeatInterval
from core.db.models import ReminderRecord
from core.embeds import info_embed, make_embed, success_embed
from core.errors import report_error
from core.exceptions import UserFacingError
from core.logger import get_logger
from core.modules import ModuleCog
from core.time import format_duration

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()

MAX_REMINDERS_PER_USER = 25
"""Pending reminders and recurring schedules one user may hold at once."""


class RemindFlags(commands.FlagConverter):
    """Options for ``remindme``; prefix usage is ``!remindme 10m message: stretch dm: true``."""

    message: str = commands.flag(description="What you want to be reminded about")
    dm: bool = commands.flag(
        default=False, description="Deliver this reminder by direct message only"
    )


class RepeatFlags(commands.FlagConverter):
    """Options for ``remindrepeat``."""

    message: str = commands.flag(description="Message content for the recurring broadcast")
    channel: discord.TextChannel | None = commands.flag(
        default=None, description="Channel to broadcast in (defaults to the current channel)"
    )


def next_occurrence(reminder: ReminderRecord, now: datetime) -> datetime:
    """When a recurring reminder fires next.

    Counted from its scheduled time rather than from ``now`` so it never drifts by the worker's
    polling delay, and skipping any runs missed while the bot was offline.
    """
    assert reminder.repeat_interval_seconds
    interval = timedelta(seconds=reminder.repeat_interval_seconds)
    following = reminder.remind_at + interval
    if following > now:
        return following
    missed = (now - reminder.remind_at) // interval + 1
    return reminder.remind_at + interval * missed


class Reminders(ModuleCog, name="reminders"):
    """User Reminders & Scheduled Broadcasts"""

    module_name = "reminders"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        """Start the reminder background worker on cog load."""
        self.reminder_worker.start()

    async def cog_unload(self) -> None:
        """Stop the reminder background worker on cog unload."""
        self.reminder_worker.cancel()

    @tasks.loop(seconds=15.0)
    async def reminder_worker(self) -> None:
        """Check and dispatch expired reminders and recurring schedules concurrently."""
        now = datetime.now(UTC)
        try:
            due = await self.bot.reminder_repo.get_due_reminders(now)
        except Exception as exc:
            report_error(exc, source="task", command="reminder_worker")
            return

        if not due:
            return
        outcomes = await asyncio.gather(
            *(self._deliver_reminder(reminder, now) for reminder in due), return_exceptions=True
        )
        for reminder, outcome in zip(due, outcomes, strict=True):
            if isinstance(outcome, BaseException):
                report_error(
                    outcome,
                    source="task",
                    command="reminder_worker",
                    user_id=reminder.user_id,
                    guild_id=reminder.guild_id,
                )

    @reminder_worker.before_loop
    async def before_reminder_worker(self) -> None:
        await self.bot.wait_until_ready()

    async def _dm_user(
        self, user_id: int, content: str, embed: discord.Embed | None = None
    ) -> bool:
        """Best-effort DM to a user; returns whether it was delivered."""
        user = self.bot.get_user(user_id)
        if user is None:
            with contextlib.suppress(discord.HTTPException):
                user = await self.bot.fetch_user(user_id)
        if user is None:
            return False
        with contextlib.suppress(discord.HTTPException):
            await user.send(content, embed=embed) if embed else await user.send(content)
            return True
        return False

    async def _post_to_channel(self, reminder: ReminderRecord, embed: discord.Embed) -> bool:
        """Deliver in the reminder's channel; returns False when it is gone or not writable."""
        guild = self.bot.get_guild(reminder.guild_id) if reminder.guild_id else None
        if guild is None or not reminder.channel_id:
            return False
        channel = guild.get_channel(reminder.channel_id)
        if not isinstance(channel, discord.TextChannel | discord.Thread):
            return False
        perms = channel.permissions_for(guild.me)
        if not (perms.send_messages and perms.embed_links):
            return False
        with contextlib.suppress(discord.HTTPException):
            await channel.send(
                content=f"🔔 <@{reminder.user_id}>, here is your reminder!", embed=embed
            )
            return True
        return False

    async def _deliver_reminder(self, reminder: ReminderRecord, now: datetime) -> None:
        """Deliver a reminder to its channel or by DM, then reschedule or clear it."""
        embed = make_embed(
            title="⏰ Reminder Alert!",
            description=reminder.message,
            footer=f"Scheduled {humanize.naturaltime(reminder.created_at)}",
            color=0xFEE75C,
        )

        if await self._post_to_channel(reminder, embed):
            pass
        elif reminder.repeat_interval_seconds and reminder.channel_id:
            # A recurring broadcast whose channel is gone would otherwise DM its creator forever.
            await self.bot.reminder_repo.delete_reminder(reminder.id)
            await self._dm_user(
                reminder.user_id,
                f"🔕 Your recurring schedule **#{reminder.id}** was cancelled because I can no "
                f"longer post in <#{reminder.channel_id}>.\nIts message was: {reminder.message}",
            )
            logger.info("recurring_reminder_cancelled", reminder_id=reminder.id)
            return
        else:
            await self._dm_user(reminder.user_id, "🔔 Here is your scheduled reminder!", embed)

        if reminder.repeat_interval_seconds:
            next_time = next_occurrence(reminder, now)
            await self.bot.reminder_repo.update_remind_at(reminder.id, next_time)
            logger.info(
                "reminder_rescheduled", reminder_id=reminder.id, next_time=next_time.isoformat()
            )
        else:
            await self.bot.reminder_repo.delete_reminder(reminder.id)
            logger.info("reminder_delivered_and_cleared", reminder_id=reminder.id)

    async def _ensure_capacity(self, user_id: int) -> None:
        if await self.bot.reminder_repo.count_user_reminders(user_id) >= MAX_REMINDERS_PER_USER:
            raise UserFacingError(
                f"You can have at most {MAX_REMINDERS_PER_USER} pending reminders. "
                "Cancel one with `/reminders delete <id>` first.",
                title="Too Many Reminders",
            )

    @commands.hybrid_command(
        name="remindme",
        aliases=["remind", "timer"],
        description="Set a personal reminder for a duration from now",
    )
    @discord.app_commands.describe(
        duration="Duration until reminder (e.g. '10m', '2h', '1d', '1w')",
    )
    async def remindme(
        self, ctx: BotContext, duration: ReminderDuration, *, flags: RemindFlags
    ) -> None:
        """Set a personal reminder with automatic expiration notification."""
        await self._ensure_capacity(ctx.author.id)

        remind_at = datetime.now(UTC) + duration
        remind_ts = int(remind_at.timestamp())
        in_guild = ctx.guild is not None and not flags.dm

        record = await self.bot.reminder_repo.create_reminder(
            user_id=ctx.author.id,
            guild_id=ctx.guild.id if ctx.guild and in_guild else None,
            channel_id=ctx.channel.id if in_guild else None,
            message=flags.message,
            remind_at=remind_at,
        )

        delivery_target = f"<#{ctx.channel.id}>" if in_guild else "Direct Message"
        await ctx.send(
            embed=success_embed(
                title="⏰ Reminder Set!",
                description=(
                    f"I will remind you <t:{remind_ts}:R> (<t:{remind_ts}:F>).\n\n"
                    f"**Note:** {flags.message}\n"
                    f"**Destination:** {delivery_target}"
                ),
                footer=f"Reminder ID: #{record.id} • Use /reminders delete to cancel",
            )
        )

    @commands.hybrid_command(
        name="remindrepeat",
        aliases=["repeatreminder", "recurring"],
        description="Schedule a repeating reminder or periodic announcement",
    )
    @discord.app_commands.describe(interval="Repeating interval (e.g. '1h', '6h', '1d', min: 1m)")
    @discord.app_commands.default_permissions(manage_guild=True)
    @commands.guild_only()
    @checks.mod_or_permissions(manage_guild=True)
    async def remindrepeat(
        self, ctx: GuildContext, interval: RepeatInterval, *, flags: RepeatFlags
    ) -> None:
        """Schedule a recurring message broadcast with interval repetition."""
        await self._ensure_capacity(ctx.author.id)

        target_channel = flags.channel or ctx.channel
        first_fire = datetime.now(UTC) + interval
        fire_ts = int(first_fire.timestamp())
        interval_seconds = int(interval.total_seconds())

        record = await self.bot.reminder_repo.create_reminder(
            user_id=ctx.author.id,
            guild_id=ctx.guild.id,
            channel_id=target_channel.id,
            message=flags.message,
            remind_at=first_fire,
            repeat_interval_seconds=interval_seconds,
        )

        await ctx.send(
            embed=success_embed(
                title="🔁 Recurring Schedule Activated!",
                description=(
                    f"Broadcasting to {target_channel.mention} every "
                    f"**{format_duration(interval_seconds)}**.\n\n"
                    f"**First Broadcast:** <t:{fire_ts}:R> (<t:{fire_ts}:F>)\n"
                    f"**Message:** {flags.message}"
                ),
                footer=f"Schedule ID: #{record.id} • Cancel via /reminders delete {record.id}",
            )
        )

    @commands.hybrid_group(
        name="reminders",
        aliases=["remindlist"],
        description="Inspect and manage your active reminders",
    )
    async def reminders(self, ctx: BotContext) -> None:
        """Inspect and manage your active reminders."""
        if ctx.invoked_subcommand is None:
            await self.reminders_list.callback(self, ctx)

    @reminders.command(name="list", description="List all your currently pending reminders")
    async def reminders_list(self, ctx: BotContext) -> None:
        """List all your currently pending reminders."""
        user_reminders = await self.bot.reminder_repo.get_user_reminders(ctx.author.id)
        if not user_reminders:
            await ctx.send(
                embed=info_embed(
                    title="Your Reminders",
                    description=(
                        "You do not have any pending reminders.\n"
                        "Create one with `/remindme <duration> <message>`."
                    ),
                ),
                ephemeral=True,
            )
            return

        fields = []
        for r in user_reminders[:15]:
            ts = int(r.remind_at.timestamp())
            dest = f"<#{r.channel_id}>" if r.channel_id else "Direct Message"
            repeat_info = (
                f" • 🔁 Every {format_duration(r.repeat_interval_seconds)}"
                if r.repeat_interval_seconds
                else ""
            )
            fields.append(
                (
                    f"Reminder #{r.id} (<t:{ts}:R>)",
                    f"**Note:** {r.message[:100]}\n**Destination:** {dest}{repeat_info}",
                    False,
                )
            )

        await ctx.send(
            embed=make_embed(
                title=f"Pending Reminders ({len(user_reminders)})",
                description="Use `/reminders delete <id>` to cancel any active reminder.",
                fields=fields,
                footer=f"Requested by {ctx.author}",
            ),
            ephemeral=True,
        )

    @reminders.command(name="delete", description="Cancel and remove an active reminder by ID")
    @discord.app_commands.describe(reminder_id="The numeric ID of the reminder to cancel")
    async def reminders_delete(self, ctx: BotContext, reminder_id: int) -> None:
        """Cancel and remove an active reminder by ID."""
        reminder = await self.bot.reminder_repo.get_reminder(reminder_id)
        if not reminder:
            raise UserFacingError(f"Reminder `#{reminder_id}` was not found.", title="Not Found")

        is_owner = self.bot.config.is_owner(ctx.author.id)
        is_creator = reminder.user_id == ctx.author.id
        is_guild_admin = (
            isinstance(ctx.author, discord.Member)
            and ctx.guild is not None
            and ctx.author.guild_permissions.administrator
            and reminder.guild_id == ctx.guild.id
        )
        if not (is_owner or is_creator or is_guild_admin):
            raise UserFacingError(
                "You can only delete reminders you created.", title="Permission Denied"
            )

        await self.bot.reminder_repo.delete_reminder(reminder_id)
        await ctx.send(
            embed=success_embed(
                title="Reminder Cancelled",
                description=f"Successfully deleted reminder `#{reminder_id}`.",
            )
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Reminders(bot))
