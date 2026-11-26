"""Domain service handling business logic, execution, and audit logging for moderation actions."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Coroutine, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord
import humanize

from core.cards import NO_MENTIONS, modlog_case_card
from core.checks import get_audit_reason
from core.embeds import EmbedColor, make_embed
from core.exceptions import HierarchyError
from core.hierarchy import validate_hierarchy
from core.logger import get_logger

if TYPE_CHECKING:
    from bot import Tg9Bot
    from core.context import GuildContext
    from core.db.models import ModCase, WarningAction, WarningRecord

logger = get_logger()

BULK_BAN_LIMIT = 200
"""Discord accepts at most this many user IDs per bulk-ban request."""

_background_tasks: set[asyncio.Task[None]] = set()

Actor = discord.Member | discord.User
Target = discord.Member | discord.User | discord.Object


def _spawn(coro: Coroutine[Any, Any, None]) -> None:
    """Run a coroutine in the background while keeping a strong reference to the task."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def _chunks(items: Sequence[int], size: int) -> Iterator[Sequence[int]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def _dm(user: discord.abc.Messageable, message: str) -> None:
    """Best-effort direct message; users with closed DMs are silently skipped."""
    with contextlib.suppress(discord.Forbidden, discord.HTTPException):
        await user.send(message)


def validate_target(ctx: GuildContext, member: discord.Member) -> None:
    """Enforce role hierarchy and protection rules against target member."""
    validate_hierarchy(ctx, member)


async def get_modlog_channel(
    bot: Tg9Bot, guild: discord.Guild
) -> discord.TextChannel | discord.Thread | None:
    """Resolve the guild's configured modlog channel, if it is set and usable."""
    settings = await bot.guild_repo.get(guild.id)
    if not settings or not settings.modlog_channel_id:
        return None
    channel = guild.get_channel_or_thread(settings.modlog_channel_id)
    if isinstance(channel, discord.TextChannel | discord.Thread):
        return channel
    return None


async def _dispatch_modlog(
    bot: Tg9Bot,
    guild: discord.Guild,
    case: ModCase,
    target: Target,
    moderator: Actor,
) -> None:
    """Background task to deliver and persist the modlog audit case card."""
    try:
        channel = await get_modlog_channel(bot, guild)
        if channel is None:
            return

        user_display = None
        if isinstance(target, discord.Member | discord.User):
            user_display = target
        else:
            with contextlib.suppress(discord.HTTPException):
                user_display = await bot.fetch_user(target.id)

        card = modlog_case_card(case, user=user_display, moderator=moderator)
        message = await channel.send(view=card, allowed_mentions=NO_MENTIONS)
        await bot.case_repo.update_message_id(guild.id, case.case_number, message.id)
    except Exception as exc:
        logger.warning(
            "modlog_dispatch_failed",
            guild_id=guild.id,
            case_number=case.case_number,
            error=str(exc),
        )


async def _dispatch_embed(bot: Tg9Bot, guild: discord.Guild, embed: discord.Embed) -> None:
    """Background task posting a standalone embed to the modlog channel."""
    try:
        channel = await get_modlog_channel(bot, guild)
        if channel is not None:
            await channel.send(embed=embed)
    except Exception as exc:
        logger.warning("modlog_dispatch_failed", guild_id=guild.id, error=str(exc))


async def record_case(
    ctx: GuildContext,
    action: str,
    target: Target,
    reason: str,
    *,
    moderator: Actor | None = None,
    notify: bool = True,
) -> ModCase:
    """Record a moderation case in the database and dispatch the audit log asynchronously.

    ``moderator`` defaults to the command invoker; automated actions pass the bot itself so the
    audit trail never blames a human for something they did not do. ``notify=False`` skips the
    per-case modlog post (used by bulk operations that post one summary instead).
    """
    actor: Actor = moderator or ctx.author
    case = await ctx.bot.case_repo.create_case(
        guild_id=ctx.guild.id,
        action=action,
        user_id=target.id,
        moderator_id=actor.id,
        reason=reason,
    )
    if notify:
        _spawn(_dispatch_modlog(ctx.bot, ctx.guild, case, target, actor))
    return case


async def edit_case_reason(
    ctx: GuildContext,
    case_number: int,
    new_reason: str,
) -> tuple[bool, str, ModCase | None]:
    """Update a case's reason in SQLite and live-edit its audit log embed in Discord."""
    case = await ctx.bot.case_repo.get_case(ctx.guild.id, case_number)
    if not case:
        return False, f"Case #{case_number} was not found for this server.", None

    await ctx.bot.case_repo.update_reason(ctx.guild.id, case_number, new_reason)
    updated_case = case.model_copy(update={"reason": new_reason})

    if case.message_id:
        channel = await get_modlog_channel(ctx.bot, ctx.guild)
        if channel is not None:
            with contextlib.suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                msg = await channel.fetch_message(case.message_id)
                target = ctx.guild.get_member(case.user_id) or await ctx.bot.fetch_user(
                    case.user_id
                )
                mod = ctx.guild.get_member(case.moderator_id) or await ctx.bot.fetch_user(
                    case.moderator_id
                )
                await msg.edit(
                    view=modlog_case_card(updated_case, user=target, moderator=mod),
                    allowed_mentions=NO_MENTIONS,
                )

    return True, f"Case #{case_number} reason has been successfully updated.", updated_case


@dataclass(slots=True)
class WarnResult:
    """Outcome of issuing a warning, including any automated escalation."""

    case: ModCase
    warning: WarningRecord
    total_points: int
    escalation: WarningAction | None = None
    escalation_applied: bool = False
    escalation_case: ModCase | None = None


async def _apply_escalation(
    ctx: GuildContext,
    member: discord.Member,
    action: WarningAction,
    total_points: int,
    trigger_case: ModCase,
) -> ModCase | None:
    """Execute an escalation action; returns its case, or None when Discord refused it."""
    guild = ctx.guild
    reason = (
        f"Automated warning escalation ({total_points} points reached; "
        f"triggered by case #{trigger_case.case_number})"
    )
    case_reason = reason
    try:
        match action.action:
            case "timeout":
                delta = timedelta(seconds=action.duration_seconds or 3600)
                await member.timeout(delta, reason=reason)
                case_reason = f"{reason}: {humanize.precisedelta(delta)}"
            case "kick":
                await member.kick(reason=reason)
            case "ban":
                await member.ban(reason=reason, delete_message_seconds=0)
            case "softban":
                await member.ban(reason=reason, delete_message_seconds=86400)
                try:
                    await guild.unban(member, reason="Automated softban unban")
                except (discord.Forbidden, discord.HTTPException) as exc:
                    logger.error(
                        "softban_unban_failed",
                        guild_id=guild.id,
                        user_id=member.id,
                        error=str(exc),
                    )
                    case_reason = f"{reason} (unban failed; user remains banned)"
            case other:
                logger.error("unknown_escalation_action", action=other, guild_id=guild.id)
                return None
    except (discord.Forbidden, discord.HTTPException) as exc:
        logger.warning(
            "warning_escalation_failed",
            guild_id=guild.id,
            user_id=member.id,
            action=action.action,
            error=str(exc),
        )
        return None

    return await record_case(
        ctx,
        action=action.action,
        target=member,
        reason=case_reason,
        moderator=guild.me,
    )


async def warn_member(
    ctx: GuildContext,
    member: discord.Member,
    reason: str = "Not specified",
    points: int | None = None,
) -> WarnResult:
    """Validate hierarchy, record warning points, trigger automated escalations, and audit log."""
    validate_target(ctx, member)

    if points is None:
        matched_reason = await ctx.bot.warning_repo.get_reason(ctx.guild.id, reason)
        resolved_points = matched_reason.points if matched_reason else 1
    else:
        resolved_points = max(1, points)

    now = datetime.now(UTC)
    settings = await ctx.bot.warning_repo.get_settings(ctx.guild.id)
    expires_at = now + timedelta(days=settings.decay_days) if settings.decay_days > 0 else None

    prev_points = await ctx.bot.warning_repo.get_active_points(ctx.guild.id, member.id, now=now)
    new_points = prev_points + resolved_points

    case_reason = f"{reason} (+{resolved_points} pt{'s' if resolved_points != 1 else ''})"
    case = await record_case(ctx, action="warn", target=member, reason=case_reason)

    warning_record = await ctx.bot.warning_repo.create_warning(
        guild_id=ctx.guild.id,
        user_id=member.id,
        moderator_id=ctx.author.id,
        reason=reason,
        points=resolved_points,
        expires_at=expires_at,
        case_number=case.case_number,
    )

    actions = await ctx.bot.warning_repo.get_actions(ctx.guild.id)
    triggered = [a for a in actions if prev_points < a.points <= new_points]
    planned = max(triggered, key=lambda a: a.points) if triggered else None

    notice = ""
    if planned is not None:
        label = (
            f"{humanize.precisedelta(timedelta(seconds=planned.duration_seconds or 3600))} timeout"
            if planned.action == "timeout"
            else planned.action
        )
        notice = f"\nReaching {new_points} points triggers an automated **{label}**."

    # DM before escalating: a kicked or banned member can no longer be messaged.
    await _dm(
        member,
        f"You received a warning in **{ctx.guild.name}** by **{ctx.author}**!\n"
        f"Reason: {reason}\n"
        f"Points: +{resolved_points} (Total active points: {new_points}){notice}",
    )

    result = WarnResult(
        case=case,
        warning=warning_record,
        total_points=new_points,
        escalation=planned,
    )
    if planned is not None:
        result.escalation_case = await _apply_escalation(ctx, member, planned, new_points, case)
        result.escalation_applied = result.escalation_case is not None
    return result


async def timeout_member(
    ctx: GuildContext,
    member: discord.Member,
    duration: timedelta,
    reason: str,
) -> tuple[ModCase, str]:
    """Validate hierarchy, apply Discord timeout, notify member, and record mod case."""
    validate_target(ctx, member)
    audit_reason = get_audit_reason(ctx.author, reason)
    readable_duration = humanize.precisedelta(duration)

    await _dm(
        member,
        f"You were timed out in **{ctx.guild.name}** for **{readable_duration}** "
        f"by **{ctx.author}**!\nReason: {reason}",
    )

    await member.timeout(duration, reason=audit_reason)
    case = await record_case(
        ctx,
        action="timeout",
        target=member,
        reason=f"{reason} (Duration: {readable_duration})",
    )
    return case, readable_duration


async def untimeout_member(
    ctx: GuildContext,
    member: discord.Member,
    reason: str,
) -> ModCase:
    """Validate hierarchy, remove Discord timeout, notify member, and record mod case."""
    validate_target(ctx, member)
    audit_reason = get_audit_reason(ctx.author, reason)

    await _dm(
        member,
        f"Your timeout in **{ctx.guild.name}** was removed by **{ctx.author}**!\nReason: {reason}",
    )

    await member.timeout(None, reason=audit_reason)
    return await record_case(ctx, action="untimeout", target=member, reason=reason)


async def kick_member(
    ctx: GuildContext,
    member: discord.Member,
    reason: str,
) -> ModCase:
    """Validate hierarchy, notify member, perform guild kick, and record the case."""
    validate_target(ctx, member)
    audit_reason = get_audit_reason(ctx.author, reason)

    await _dm(
        member,
        f"You were kicked from **{ctx.guild.name}** by **{ctx.author}**!\nReason: {reason}",
    )

    await member.kick(reason=audit_reason)
    return await record_case(ctx, action="kick", target=member, reason=reason)


async def ban_member(
    ctx: GuildContext,
    member: discord.Member,
    reason: str,
) -> ModCase:
    """Validate hierarchy, notify member, perform guild ban, and record the case."""
    validate_target(ctx, member)
    audit_reason = get_audit_reason(ctx.author, reason)

    await _dm(
        member,
        f"You were banned from **{ctx.guild.name}** by **{ctx.author}**!\nReason: {reason}",
    )

    await member.ban(reason=audit_reason)
    return await record_case(ctx, action="ban", target=member, reason=reason)


async def softban_member(
    ctx: GuildContext,
    member: discord.Member,
    days: int = 1,
    reason: str = "Not specified",
) -> ModCase:
    """Ban a user and immediately unban them to purge recent messages without permanent ban."""
    validate_target(ctx, member)
    clean_days = max(1, min(7, days))
    audit_reason = get_audit_reason(ctx.author, f"Softban ({clean_days}d purge): {reason}")

    await _dm(
        member,
        f"You were softbanned from **{ctx.guild.name}** by **{ctx.author}**!\nReason: {reason}",
    )

    await ctx.guild.ban(member, reason=audit_reason, delete_message_seconds=clean_days * 86400)
    await ctx.guild.unban(member, reason=f"Softban unban: {reason}")
    return await record_case(ctx, action="softban", target=member, reason=reason)


async def tempban_member(
    ctx: GuildContext,
    member: discord.Member,
    duration: timedelta,
    reason: str = "Not specified",
) -> tuple[ModCase, datetime]:
    """Temporarily ban a member; the expiry is persisted before the ban so it can't be lost."""
    validate_target(ctx, member)
    unban_at = datetime.now(UTC) + duration
    duration_str = humanize.naturaldelta(duration)
    audit_reason = get_audit_reason(ctx.author, f"Tempban ({duration_str}): {reason}")

    await _dm(
        member,
        f"You were temporarily banned from **{ctx.guild.name}** for {duration_str}!\n"
        f"Reason: {reason}",
    )

    # Schedule first: if this write fails nobody is banned; if the ban fails we roll it back.
    # The reverse order could leave a user permanently banned with no scheduled unban.
    await ctx.bot.tempban_repo.add_tempban(ctx.guild.id, member.id, unban_at, reason)
    try:
        await member.ban(reason=audit_reason)
    except BaseException:
        await ctx.bot.tempban_repo.remove_tempban(ctx.guild.id, member.id)
        raise

    case_reason = f"{reason} (Until {unban_at.strftime('%Y-%m-%d %H:%M UTC')})"
    case = await record_case(ctx, action="tempban", target=member, reason=case_reason)
    return case, unban_at


async def hackban_user(
    ctx: GuildContext,
    user_id: int,
    reason: str = "Not specified",
) -> tuple[discord.User | discord.Member | None, ModCase]:
    """Pre-emptively ban a malicious user ID before they join the server."""
    if user_id == ctx.guild.owner_id:
        raise HierarchyError("You cannot ban the server owner.")
    if user_id == ctx.guild.me.id:
        raise HierarchyError("I cannot ban myself.")
    if user_id == ctx.author.id:
        raise HierarchyError("You cannot ban yourself.")

    member = ctx.guild.get_member(user_id)
    if member:
        case = await ban_member(ctx, member, reason)
        return member, case

    audit_reason = get_audit_reason(ctx.author, f"Pre-ban / Hackban: {reason}")
    target_obj = discord.Object(id=user_id)
    await ctx.guild.ban(target_obj, reason=audit_reason)

    user_obj: discord.User | None = None
    with contextlib.suppress(discord.HTTPException):
        user_obj = await ctx.bot.fetch_user(user_id)

    case = await record_case(ctx, action="hackban", target=user_obj or target_obj, reason=reason)
    return user_obj, case


async def unban_member(
    ctx: GuildContext,
    user_id: int,
    reinvite: bool = False,
    reason: str = "Not specified",
) -> tuple[discord.User | None, bool, ModCase]:
    """Unban a user by ID and optionally generate and deliver a single-use reinvite link."""
    audit_reason = get_audit_reason(ctx.author, f"Unban: {reason}")
    user_obj: discord.User | None = None
    with contextlib.suppress(discord.HTTPException):
        user_obj = await ctx.bot.fetch_user(user_id)

    target: discord.User | discord.Object = user_obj or discord.Object(id=user_id)
    await ctx.guild.unban(target, reason=audit_reason)
    await ctx.bot.tempban_repo.remove_tempban(ctx.guild.id, user_id)

    case = await record_case(ctx, action="unban", target=target, reason=reason)
    reinvited = False

    channel = ctx.channel
    if reinvite and user_obj and isinstance(channel, discord.TextChannel | discord.VoiceChannel):
        with contextlib.suppress(discord.Forbidden, discord.HTTPException):
            invite = await channel.create_invite(
                max_uses=1,
                max_age=86400,
                unique=True,
                reason=f"Unban reinvite for {user_obj}",
            )
            await user_obj.send(
                f"You were unbanned from **{ctx.guild.name}** by **{ctx.author}**!\n"
                f"Here is a one-time invite link to rejoin: {invite.url}"
            )
            reinvited = True

    return user_obj, reinvited, case


@dataclass(slots=True)
class MassBanResult:
    """Outcome of a bulk ban: who was banned, who was skipped or refused, and the cases."""

    banned: list[int] = field(default_factory=list)
    failed: list[int] = field(default_factory=list)
    cases: list[ModCase] = field(default_factory=list)


def massban_summary_embed(
    moderator: Actor,
    result: MassBanResult,
    reason: str,
) -> discord.Embed:
    """Build the single modlog embed that represents an entire mass ban."""
    case_range = "None"
    if result.cases:
        first, last = result.cases[0].case_number, result.cases[-1].case_number
        case_range = f"#{first}" if first == last else f"#{first} to #{last}"

    preview = ", ".join(str(uid) for uid in result.banned[:20])
    if len(result.banned) > 20:
        preview += f" … and {len(result.banned) - 20} more"

    return make_embed(
        title=f"Mass Ban | {len(result.banned)} user(s)",
        color=EmbedColor.ERROR,
        fields=[
            ("Moderator", f"{moderator} ({moderator.id})", True),
            ("Banned / Failed", f"{len(result.banned)} / {len(result.failed)}", True),
            ("Cases", case_range, True),
            ("Reason", reason, False),
            ("User IDs", f"`{preview}`" if preview else "None", False),
        ],
        timestamp=datetime.now(UTC),
    )


async def massban_users(
    ctx: GuildContext,
    user_ids: list[int],
    reason: str = "Not specified",
) -> MassBanResult:
    """Ban many user IDs via Discord's bulk-ban endpoint, posting one summary to the modlog.

    Every banned user still gets their own case for history lookups, but the modlog channel
    receives a single summary embed instead of one message per user.
    """
    result = MassBanResult()
    protected = {ctx.guild.owner_id, ctx.guild.me.id, ctx.author.id}

    candidates = []
    for uid in user_ids:
        if uid in protected:
            result.failed.append(uid)
            continue
        member = ctx.guild.get_member(uid)
        if member is not None:
            try:
                validate_target(ctx, member)
            except HierarchyError:
                result.failed.append(uid)
                continue
        candidates.append(uid)

    audit_reason = get_audit_reason(ctx.author, f"Massban: {reason}")
    for chunk in _chunks(candidates, BULK_BAN_LIMIT):
        try:
            outcome = await ctx.guild.bulk_ban(
                [discord.Object(id=uid) for uid in chunk],
                reason=audit_reason,
                delete_message_seconds=0,
            )
        except discord.HTTPException as exc:
            logger.warning("bulk_ban_failed", guild_id=ctx.guild.id, error=str(exc))
            result.failed.extend(chunk)
            continue
        result.banned.extend(user.id for user in outcome.banned)
        result.failed.extend(user.id for user in outcome.failed)

    for uid in result.banned:
        target: Target = ctx.guild.get_member(uid) or discord.Object(id=uid)
        result.cases.append(
            await record_case(ctx, action="massban", target=target, reason=reason, notify=False)
        )

    if result.banned:
        embed = massban_summary_embed(ctx.author, result, reason)
        _spawn(_dispatch_embed(ctx.bot, ctx.guild, embed))

    return result
