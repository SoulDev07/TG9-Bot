"""Moderation business logic, independent of any command context.

Every method takes the guild and the acting moderator explicitly, so the same code serves slash
and prefix commands, context menus and automated actors (warning escalation, tempban expiry).
Cases are announced by dispatching bot events; see :mod:`services.modlog`.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import discord
import humanize

from core.checks import get_audit_reason
from core.db.models import CaseAction, EscalationAction
from core.embeds import EmbedColor, make_embed
from core.exceptions import HierarchyError, UserFacingError
from core.hierarchy import validate_hierarchy
from core.logger import get_logger
from services.modlog import CASE_EVENT, EMBED_EVENT

if TYPE_CHECKING:
    from bot import Tg9Bot
    from core.db.models import ModCase, WarningAction, WarningRecord

logger = get_logger()

BULK_BAN_LIMIT = 200
"""Discord accepts at most this many user IDs per bulk-ban request."""

TEMPBAN_RETRY_DELAY = timedelta(minutes=10)
"""How long to wait before retrying an unban Discord refused (e.g. missing permission)."""

type Actor = discord.Member | discord.User
type Target = discord.Member | discord.User | discord.Object


def _chunks(items: Sequence[int], size: int) -> Iterator[Sequence[int]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def _dm(user: discord.abc.Messageable, message: str) -> None:
    """Best-effort direct message; users with closed DMs are silently skipped."""
    with contextlib.suppress(discord.Forbidden, discord.HTTPException):
        await user.send(message)


@dataclass(slots=True)
class WarnResult:
    """Outcome of issuing a warning, including any automated escalation."""

    case: ModCase
    warning: WarningRecord
    total_points: int
    escalation: WarningAction | None = None
    escalation_applied: bool = False
    escalation_case: ModCase | None = None


@dataclass(slots=True)
class MassBanResult:
    """Outcome of a bulk ban: who was banned, who was skipped or refused, and the cases."""

    banned: list[int] = field(default_factory=list)
    failed: list[int] = field(default_factory=list)
    cases: list[ModCase] = field(default_factory=list)


def massban_summary_embed(moderator: Actor, result: MassBanResult, reason: str) -> discord.Embed:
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


class ModerationService:
    """Moderation actions with hierarchy checks, DMs, Discord calls and case recording."""

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    # -- helpers ---------------------------------------------------------------------------

    def validate_target(self, guild: discord.Guild, actor: Actor, member: discord.Member) -> None:
        """Enforce role hierarchy and protection rules against the target member."""
        validate_hierarchy(self.bot, guild, actor, member)

    async def record_case(
        self,
        guild: discord.Guild,
        action: CaseAction,
        target: Target,
        reason: str,
        moderator: Actor,
        *,
        notify: bool = True,
    ) -> ModCase:
        """Record a case and, unless ``notify`` is false, announce it for the modlog.

        Automated actions pass the bot itself as ``moderator`` so the audit trail never blames a
        human for something they did not do.
        """
        case = await self.bot.case_repo.create_case(
            guild_id=guild.id,
            action=action,
            user_id=target.id,
            moderator_id=moderator.id,
            reason=reason,
        )
        if notify:
            self.bot.dispatch(CASE_EVENT, guild, case, target, moderator)
        return case

    # -- warnings --------------------------------------------------------------------------

    async def _apply_escalation(
        self,
        guild: discord.Guild,
        member: discord.Member,
        action: WarningAction,
        total_points: int,
        trigger_case: ModCase,
    ) -> ModCase | None:
        """Execute an escalation action; returns its case, or None when Discord refused it."""
        reason = (
            f"Automated warning escalation ({total_points} points reached; "
            f"triggered by case #{trigger_case.case_number})"
        )
        case_reason = reason
        try:
            match action.action:
                case EscalationAction.TIMEOUT:
                    delta = timedelta(seconds=action.duration_seconds or 3600)
                    await member.timeout(delta, reason=reason)
                    case_reason = f"{reason}: {humanize.precisedelta(delta)}"
                case EscalationAction.KICK:
                    await member.kick(reason=reason)
                case EscalationAction.BAN:
                    await member.ban(reason=reason, delete_message_seconds=0)
                case EscalationAction.SOFTBAN:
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
        except (discord.Forbidden, discord.HTTPException) as exc:
            logger.warning(
                "warning_escalation_failed",
                guild_id=guild.id,
                user_id=member.id,
                action=action.action,
                error=str(exc),
            )
            return None

        return await self.record_case(
            guild,
            CaseAction(action.action.value),
            member,
            case_reason,
            guild.me,
        )

    async def warn(
        self,
        guild: discord.Guild,
        actor: Actor,
        member: discord.Member,
        reason: str = "Not specified",
        points: int | None = None,
    ) -> WarnResult:
        """Validate hierarchy, record warning points, trigger automated escalations, and log."""
        self.validate_target(guild, actor, member)
        warnings = self.bot.warning_repo

        if points is None:
            matched = await warnings.get_reason(guild.id, reason)
            resolved_points = matched.points if matched else 1
        else:
            resolved_points = max(1, points)

        now = datetime.now(UTC)
        settings = await warnings.get_settings(guild.id)
        expires_at = now + timedelta(days=settings.decay_days) if settings.decay_days > 0 else None
        case_reason = f"{reason} (+{resolved_points} pt{'s' if resolved_points != 1 else ''})"

        # One transaction under the writer lock: the point total that decides escalation, the
        # case and the warning row cannot interleave with another moderator's warning, so a
        # threshold fires exactly once and a failure never leaves a case without its warning.
        async with self.bot.db.write():
            prev_points = await warnings.get_active_points(guild.id, member.id, now=now)
            case = await self.bot.case_repo.create_case(
                guild.id, CaseAction.WARN, member.id, actor.id, case_reason
            )
            warning_record = await warnings.create_warning(
                guild_id=guild.id,
                user_id=member.id,
                moderator_id=actor.id,
                reason=reason,
                points=resolved_points,
                expires_at=expires_at,
                case_number=case.case_number,
            )
        self.bot.dispatch(CASE_EVENT, guild, case, member, actor)

        new_points = prev_points + resolved_points
        actions = await warnings.get_actions(guild.id)
        triggered = [a for a in actions if prev_points < a.points <= new_points]
        planned = max(triggered, key=lambda a: a.points) if triggered else None

        notice = ""
        if planned is not None:
            label = (
                f"{humanize.precisedelta(timedelta(seconds=planned.duration_seconds or 3600))} "
                "timeout"
                if planned.action == EscalationAction.TIMEOUT
                else planned.action.value
            )
            notice = f"\nReaching {new_points} points triggers an automated **{label}**."

        # DM before escalating: a kicked or banned member can no longer be messaged.
        await _dm(
            member,
            f"You received a warning in **{guild.name}** by **{actor}**!\n"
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
            result.escalation_case = await self._apply_escalation(
                guild, member, planned, new_points, case
            )
            result.escalation_applied = result.escalation_case is not None
        return result

    async def pardon_warning(
        self, guild: discord.Guild, actor: Actor, warning_id: int
    ) -> tuple[WarningRecord, ModCase]:
        """Pardon a warning, keeping it on record, and log a ``pardon`` case.

        Raises:
            UserFacingError: If the warning does not exist or was already pardoned.
        """
        async with self.bot.db.write():
            warning = await self.bot.warning_repo.pardon_warning(guild.id, warning_id, actor.id)
            if warning is None:
                raise UserFacingError(
                    f"Warning `#{warning_id}` was not found for this server, or is already pardoned."
                )
            case = await self.bot.case_repo.create_case(
                guild.id,
                CaseAction.PARDON,
                warning.user_id,
                actor.id,
                f"Pardoned warning #{warning.id} (-{warning.points} pt"
                f"{'s' if warning.points != 1 else ''}): {warning.reason}",
            )
        target: Target = guild.get_member(warning.user_id) or discord.Object(id=warning.user_id)
        self.bot.dispatch(CASE_EVENT, guild, case, target, actor)
        return warning, case

    # -- direct actions --------------------------------------------------------------------

    async def timeout(
        self,
        guild: discord.Guild,
        actor: Actor,
        member: discord.Member,
        duration: timedelta,
        reason: str,
    ) -> tuple[ModCase, str]:
        """Validate hierarchy, apply Discord timeout, notify member, and record the case."""
        self.validate_target(guild, actor, member)
        audit_reason = get_audit_reason(actor, reason)
        readable = humanize.precisedelta(duration)

        await _dm(
            member,
            f"You were timed out in **{guild.name}** for **{readable}** by **{actor}**!\n"
            f"Reason: {reason}",
        )
        await member.timeout(duration, reason=audit_reason)
        case = await self.record_case(
            guild, CaseAction.TIMEOUT, member, f"{reason} (Duration: {readable})", actor
        )
        return case, readable

    async def untimeout(
        self, guild: discord.Guild, actor: Actor, member: discord.Member, reason: str
    ) -> ModCase:
        """Validate hierarchy, remove Discord timeout, notify member, and record the case."""
        self.validate_target(guild, actor, member)
        audit_reason = get_audit_reason(actor, reason)

        await _dm(
            member,
            f"Your timeout in **{guild.name}** was removed by **{actor}**!\nReason: {reason}",
        )
        await member.timeout(None, reason=audit_reason)
        return await self.record_case(guild, CaseAction.UNTIMEOUT, member, reason, actor)

    async def kick(
        self, guild: discord.Guild, actor: Actor, member: discord.Member, reason: str
    ) -> ModCase:
        """Validate hierarchy, notify member, perform guild kick, and record the case."""
        self.validate_target(guild, actor, member)
        audit_reason = get_audit_reason(actor, reason)

        await _dm(
            member, f"You were kicked from **{guild.name}** by **{actor}**!\nReason: {reason}"
        )
        await member.kick(reason=audit_reason)
        return await self.record_case(guild, CaseAction.KICK, member, reason, actor)

    async def ban(
        self, guild: discord.Guild, actor: Actor, member: discord.Member, reason: str
    ) -> ModCase:
        """Validate hierarchy, notify member, perform guild ban, and record the case."""
        self.validate_target(guild, actor, member)
        audit_reason = get_audit_reason(actor, reason)

        await _dm(
            member, f"You were banned from **{guild.name}** by **{actor}**!\nReason: {reason}"
        )
        await member.ban(reason=audit_reason)
        return await self.record_case(guild, CaseAction.BAN, member, reason, actor)

    async def softban(
        self,
        guild: discord.Guild,
        actor: Actor,
        member: discord.Member,
        days: int = 1,
        reason: str = "Not specified",
    ) -> tuple[ModCase, bool]:
        """Ban then immediately unban to purge recent messages.

        Returns the case and whether the unban succeeded. If Discord refuses the unban the
        member stays banned; the case still records what happened and says so.
        """
        self.validate_target(guild, actor, member)
        clean_days = max(1, min(7, days))
        audit_reason = get_audit_reason(actor, f"Softban ({clean_days}d purge): {reason}")

        await _dm(
            member,
            f"You were softbanned from **{guild.name}** by **{actor}**!\nReason: {reason}",
        )
        await guild.ban(member, reason=audit_reason, delete_message_seconds=clean_days * 86400)

        case_reason = reason
        unbanned = True
        try:
            await guild.unban(member, reason=f"Softban unban: {reason}")
        except (discord.Forbidden, discord.HTTPException) as exc:
            unbanned = False
            logger.error(
                "softban_unban_failed", guild_id=guild.id, user_id=member.id, error=str(exc)
            )
            case_reason = f"{reason} (unban failed; user remains banned)"

        case = await self.record_case(guild, CaseAction.SOFTBAN, member, case_reason, actor)
        return case, unbanned

    async def tempban(
        self,
        guild: discord.Guild,
        actor: Actor,
        member: discord.Member,
        duration: timedelta,
        reason: str = "Not specified",
    ) -> tuple[ModCase, datetime]:
        """Temporarily ban a member; the expiry is persisted before the ban so it can't be lost."""
        self.validate_target(guild, actor, member)
        unban_at = datetime.now(UTC) + duration
        duration_str = humanize.naturaldelta(duration)
        audit_reason = get_audit_reason(actor, f"Tempban ({duration_str}): {reason}")

        await _dm(
            member,
            f"You were temporarily banned from **{guild.name}** for {duration_str}!\n"
            f"Reason: {reason}",
        )

        # Schedule first: if this write fails nobody is banned; if the ban fails we roll it back.
        # The reverse order could leave a user permanently banned with no scheduled unban.
        await self.bot.tempban_repo.add_tempban(guild.id, member.id, unban_at, reason)
        try:
            await member.ban(reason=audit_reason)
        except BaseException:
            await self.bot.tempban_repo.remove_tempban(guild.id, member.id)
            raise

        case_reason = f"{reason} (Until {unban_at.strftime('%Y-%m-%d %H:%M UTC')})"
        case = await self.record_case(guild, CaseAction.TEMPBAN, member, case_reason, actor)
        return case, unban_at

    async def expire_tempban(
        self, guild_id: int, user_id: int, reason: str, now: datetime
    ) -> ModCase | None:
        """Lift one expired tempban and log it; keep and retry later if Discord refuses."""
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            # The bot is no longer in this guild, so there is nothing left to unban.
            await self.bot.tempban_repo.remove_tempban(guild_id, user_id)
            return None

        try:
            await guild.unban(discord.Object(id=user_id), reason=f"Tempban expired: {reason}")
        except discord.NotFound:
            await self.bot.tempban_repo.remove_tempban(guild_id, user_id)
            return None  # Already unbanned manually; that unban has its own case.
        except (discord.Forbidden, discord.HTTPException) as exc:
            logger.warning(
                "tempban_unban_failed", guild_id=guild_id, user_id=user_id, error=str(exc)
            )
            await self.bot.tempban_repo.add_tempban(
                guild_id, user_id, now + TEMPBAN_RETRY_DELAY, reason
            )
            return None

        await self.bot.tempban_repo.remove_tempban(guild_id, user_id)
        logger.info("tempban_expired_unbanned", guild_id=guild_id, user_id=user_id)
        return await self.record_case(
            guild,
            CaseAction.UNBAN,
            discord.Object(id=user_id),
            f"Tempban expired: {reason}",
            guild.me,
        )

    async def hackban(
        self,
        guild: discord.Guild,
        actor: Actor,
        user_id: int,
        reason: str = "Not specified",
    ) -> tuple[discord.User | discord.Member | None, ModCase]:
        """Pre-emptively ban a malicious user ID before they join the server."""
        if user_id == guild.owner_id:
            raise HierarchyError("You cannot ban the server owner.")
        if user_id == guild.me.id:
            raise HierarchyError("I cannot ban myself.")
        if user_id == actor.id:
            raise HierarchyError("You cannot ban yourself.")

        member = guild.get_member(user_id)
        if member:
            return member, await self.ban(guild, actor, member, reason)

        audit_reason = get_audit_reason(actor, f"Pre-ban / Hackban: {reason}")
        target_obj = discord.Object(id=user_id)
        await guild.ban(target_obj, reason=audit_reason)

        user_obj: discord.User | None = None
        with contextlib.suppress(discord.HTTPException):
            user_obj = await self.bot.fetch_user(user_id)

        case = await self.record_case(
            guild, CaseAction.HACKBAN, user_obj or target_obj, reason, actor
        )
        return user_obj, case

    async def unban(
        self,
        guild: discord.Guild,
        actor: Actor,
        user_id: int,
        reinvite: bool = False,
        reason: str = "Not specified",
        channel: discord.abc.GuildChannel | None = None,
    ) -> tuple[discord.User | None, bool, ModCase]:
        """Unban a user by ID, optionally DMing a single-use invite to ``channel``."""
        audit_reason = get_audit_reason(actor, f"Unban: {reason}")
        user_obj: discord.User | None = None
        with contextlib.suppress(discord.HTTPException):
            user_obj = await self.bot.fetch_user(user_id)

        target: discord.User | discord.Object = user_obj or discord.Object(id=user_id)
        await guild.unban(target, reason=audit_reason)
        await self.bot.tempban_repo.remove_tempban(guild.id, user_id)

        case = await self.record_case(guild, CaseAction.UNBAN, target, reason, actor)
        reinvited = False

        if (
            reinvite
            and user_obj
            and isinstance(channel, discord.TextChannel | discord.VoiceChannel)
        ):
            with contextlib.suppress(discord.Forbidden, discord.HTTPException):
                invite = await channel.create_invite(
                    max_uses=1,
                    max_age=86400,
                    unique=True,
                    reason=f"Unban reinvite for {user_obj}",
                )
                await user_obj.send(
                    f"You were unbanned from **{guild.name}** by **{actor}**!\n"
                    f"Here is a one-time invite link to rejoin: {invite.url}"
                )
                reinvited = True

        return user_obj, reinvited, case

    async def massban(
        self,
        guild: discord.Guild,
        actor: Actor,
        user_ids: list[int],
        reason: str = "Not specified",
    ) -> MassBanResult:
        """Ban many user IDs via Discord's bulk-ban endpoint, posting one summary to the modlog.

        Every banned user still gets their own case for history lookups, but the modlog channel
        receives a single summary embed instead of one message per user.
        """
        result = MassBanResult()
        protected = {guild.owner_id, guild.me.id, actor.id}

        candidates: list[int] = []
        for uid in user_ids:
            if uid in protected:
                result.failed.append(uid)
                continue
            member = guild.get_member(uid)
            if member is not None:
                try:
                    self.validate_target(guild, actor, member)
                except HierarchyError:
                    result.failed.append(uid)
                    continue
            candidates.append(uid)

        audit_reason = get_audit_reason(actor, f"Massban: {reason}")
        for chunk in _chunks(candidates, BULK_BAN_LIMIT):
            try:
                outcome = await guild.bulk_ban(
                    [discord.Object(id=uid) for uid in chunk],
                    reason=audit_reason,
                    delete_message_seconds=0,
                )
            except discord.HTTPException as exc:
                logger.warning("bulk_ban_failed", guild_id=guild.id, error=str(exc))
                result.failed.extend(chunk)
                continue
            result.banned.extend(user.id for user in outcome.banned)
            result.failed.extend(user.id for user in outcome.failed)

        # All cases land in one transaction instead of one commit per banned user.
        async with self.bot.db.write():
            for uid in result.banned:
                target: Target = guild.get_member(uid) or discord.Object(id=uid)
                result.cases.append(
                    await self.record_case(
                        guild, CaseAction.MASSBAN, target, reason, actor, notify=False
                    )
                )

        if result.banned:
            self.bot.dispatch(EMBED_EVENT, guild, massban_summary_embed(actor, result, reason))

        return result
