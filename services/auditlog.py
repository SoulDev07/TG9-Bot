"""Passive server event audit logging service."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from core.cards import NO_MENTIONS
from core.embeds import EmbedColor, make_embed
from core.logger import get_logger

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()

MAX_FIELD_TEXT = 950
"""Keep message/reason snippets safely under Discord's 1024-char embed field limit."""


def truncate_field(text: str, limit: int = MAX_FIELD_TEXT) -> str:
    """Truncate ``text`` to ``limit`` characters with an ellipsis if needed."""
    cleaned = text.strip()
    if not cleaned:
        return "*Empty*"
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1] + "…"


class AuditLogService:
    """Resolves audit log destinations, checks per-event toggles, and posts event embeds."""

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    async def get_destination(
        self, guild: discord.Guild, event_key: str
    ) -> discord.TextChannel | discord.Thread | None:
        """Return the audit log channel if the module, channel, and event are all enabled."""
        settings = await self.bot.guild_repo.get(guild.id)
        if settings is None or settings.auditlog_channel_id is None:
            return None

        if not await self.bot.guild_repo.is_module_enabled(guild.id, "auditlog"):
            return None

        if not await self.bot.guild_repo.is_auditlog_event_enabled(guild.id, event_key):
            return None

        channel = guild.get_channel_or_thread(settings.auditlog_channel_id)
        if not isinstance(channel, discord.TextChannel | discord.Thread):
            return None

        perms = channel.permissions_for(guild.me)
        if not perms.send_messages or not perms.embed_links:
            return None
        return channel

    async def log_event(
        self,
        guild: discord.Guild,
        event_key: str,
        *,
        title: str,
        description: str | None = None,
        color: int = EmbedColor.INFO,
        fields: list[tuple[str, str, bool]] | None = None,
        thumbnail: str | None = None,
        footer: str | None = None,
    ) -> bool:
        """Send an audit log embed if ``event_key`` is active and deliverable."""
        channel = await self.get_destination(guild, event_key)
        if channel is None:
            return False

        embed = make_embed(
            title=title,
            description=description,
            color=color,
            fields=fields,
            footer=footer,
        )
        if thumbnail:
            embed.set_thumbnail(url=thumbnail)
        try:
            await channel.send(embed=embed, allowed_mentions=NO_MENTIONS)
            return True
        except discord.HTTPException as exc:
            logger.warning(
                "auditlog_send_failed",
                guild_id=guild.id,
                event_key=event_key,
                error=str(exc),
            )
            return False
