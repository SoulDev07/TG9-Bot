"""Modlog delivery: posts, refreshes and edits moderation case cards.

Services never post to the modlog themselves. They dispatch events on the bot and the ``Modlog``
cog forwards them here, so moderation logic stays free of Discord message plumbing and automated
actions (escalations, tempban expiry, future automod) are logged the same way as manual ones.

Events (``bot.dispatch(name, ...)``):
    ``tg9_case(guild, case, target, moderator)``  a case was recorded
    ``tg9_modlog_embed(guild, embed)``            a standalone summary embed should be posted
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

import discord

from core.cards import NO_MENTIONS, modlog_case_card
from core.exceptions import UserFacingError
from core.logger import get_logger

if TYPE_CHECKING:
    from bot import Tg9Bot
    from core.db.models import ModCase

logger = get_logger()

CASE_EVENT = "tg9_case"
EMBED_EVENT = "tg9_modlog_embed"

type Person = discord.Member | discord.User | discord.Object


class ModlogService:
    """Delivers and maintains modlog messages for a bot."""

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    async def channel(self, guild: discord.Guild) -> discord.TextChannel | discord.Thread | None:
        """Resolve the guild's configured modlog channel, if it is set and usable."""
        settings = await self.bot.guild_repo.get(guild.id)
        if not settings or not settings.modlog_channel_id:
            return None
        channel = guild.get_channel_or_thread(settings.modlog_channel_id)
        if isinstance(channel, discord.TextChannel | discord.Thread):
            return channel
        return None

    async def resolve_user(
        self, guild: discord.Guild, user_id: int
    ) -> discord.Member | discord.User | None:
        """Find a member or user for display, falling back to the API; ``None`` if unknown."""
        member = guild.get_member(user_id)
        if member is not None:
            return member
        with contextlib.suppress(discord.HTTPException):
            return await self.bot.fetch_user(user_id)
        return None

    async def post_case(
        self,
        guild: discord.Guild,
        case: ModCase,
        target: Person,
        moderator: Person,
    ) -> None:
        """Post a case card and remember its message so later edits can update it."""
        try:
            channel = await self.channel(guild)
            if channel is None:
                return

            user = target if isinstance(target, discord.Member | discord.User) else None
            if user is None:
                user = await self.resolve_user(guild, target.id)
            mod = moderator if isinstance(moderator, discord.Member | discord.User) else None

            card = modlog_case_card(case, user=user, moderator=mod)
            message = await channel.send(view=card, allowed_mentions=NO_MENTIONS)
            await self.bot.case_repo.update_message_id(guild.id, case.case_number, message.id)
        except Exception as exc:
            logger.warning(
                "modlog_dispatch_failed",
                guild_id=guild.id,
                case_number=case.case_number,
                error=str(exc),
            )

    async def post_embed(self, guild: discord.Guild, embed: discord.Embed) -> None:
        """Post a standalone embed (such as a mass-ban summary) to the modlog channel."""
        try:
            channel = await self.channel(guild)
            if channel is not None:
                await channel.send(embed=embed)
        except Exception as exc:
            logger.warning("modlog_dispatch_failed", guild_id=guild.id, error=str(exc))

    async def edit_case_reason(
        self, guild: discord.Guild, case_number: int, new_reason: str
    ) -> ModCase:
        """Change a case's reason and live-edit its modlog card.

        Raises:
            UserFacingError: If the case does not exist in this guild.
        """
        case = await self.bot.case_repo.get_case(guild.id, case_number)
        if case is None:
            raise UserFacingError(f"Case #{case_number} was not found for this server.")

        await self.bot.case_repo.update_reason(guild.id, case_number, new_reason)
        updated = case.model_copy(update={"reason": new_reason})

        if case.message_id:
            channel = await self.channel(guild)
            if channel is not None:
                with contextlib.suppress(
                    discord.NotFound, discord.Forbidden, discord.HTTPException
                ):
                    message = await channel.fetch_message(case.message_id)
                    target, mod = await asyncio.gather(
                        self.resolve_user(guild, case.user_id),
                        self.resolve_user(guild, case.moderator_id),
                    )
                    await message.edit(
                        view=modlog_case_card(updated, user=target, moderator=mod),
                        allowed_mentions=NO_MENTIONS,
                    )
        return updated
